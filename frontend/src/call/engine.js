// The rules of a live call (docs/LIVE-CALL.md) as a state machine. Events
// go in, commands come out; nothing here knows a browser, so every rule has
// a test (engine.test.js). The hook (hooks/useCall) feeds the events and
// carries out the commands.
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
//   sound {since}, silence {since}      the person's voice began / ended,
//                                       *since* ms ago
//   words {segment, text, final, lost}  the segment's words so far; lost:
//                                       the transcription gave up on it
//   offline, online                     the transcription connection
//   microphone {ok}                     the microphone was lost / is back
//   mute, unmute
//   answered {key, entryId, replyId, text}  the server made the entry; text:
//                                       its words, when they were taken from
//                                       the recording (missing: true)
//   trouble {key}                       a try to send the turn failed; it is
//                                       tried again
//   taken {key}                         the server has the entry; its words
//                                       are still to come from the recording
//   refused {key, message, ends, entryId}  there is no reply; entryId: what
//                                       was said is in the thread
//   text, part, listening, done {speech}, failed (with replyId): the reply's
//                                       stream; speech false: not all of it
//                                       could be read aloud
//   sounding {replyId}                  its first sound left the player
//   heard {replyId, index}              that part was played to its end
//   end {reason}, leave                 the person ends the call / the page
//                                       closes
//   tick                                time passed (about ten a second)
//
// Commands:
//   commit {segment}                    no more sound for this segment
//   turn {key, text, parentId, replaces, silent, segments, missing, pausedAt}
//   follow {replyId}, unfollow {replyId}
//   load {replyId, index, url, seconds}, begin {replyId}
//   quieter, louder, silence            Loore's voice
//   stop {replyId, heard}               tell the server; heard in characters
//   recording {entryId, segments}       the entry is complete
//   lessSensitive                       Loore's own voice, or a noise, was taken
//                                       for the person's while Loore spoke
//   finish {reason, text, parentId, segments, missing}

import {
  charactersHeard, hasWords, isEcho, letsLooreGoOn, onlyHesitation, placesOf,
  sentenceAt, withoutEcho, wordsOf,
} from './words';

export const RULES = {
  // From the specification.
  PAUSE_MS: 600,
  LONG_PAUSE_MS: 2500,
  MAX_DROPPED: 3,
  SILENT_MS: 8000,
  NOBODY_SPOKE_MS: 3 * 60 * 1000,
  // INTRODUCED HEURISTICS, none measured with people yet.
  // The last words of a segment come 0.2 to 0.4 s after its commit, so it is
  // committed before the pause is long enough to answer; sooner while Loore
  // speaks, where a single word decides whether it stops.
  COMMIT_MS: 400,
  COMMIT_OVER_LOORE_MS: 320,
  // That they were the last ones is said another 0.4 s later. It is not
  // waited for when a word came after the commit and then none for this
  // long; less when the sentence is closed. Should there be more after all,
  // the reply is dropped, as when the person goes on.
  LAST_WORD_MS: 300,
  SENTENCE_END_MS: 80,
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
  // "Yes" said this shortly before Loore finishes is an answer.
  ANSWER_MS: 1500,
  // Until then the entry can still be gone on with (see SAME_MOMENT_MS).
  KEEP_MS: 2500,
  // Without a transcription no word can stop Loore; speech this long does.
  UNHEARD_SPEECH_MS: 1200,
  // End waits this long for the last words.
  ENDING_MS: 2000,
  // Sounds without a word while Loore speaks: from this many on they are
  // taken for its own voice from the loudspeaker (or a loud room), and the
  // person has to be louder. A cough is one; without this Loore's voice
  // would go quieter and louder all the time.
  WORDLESS: 2,
  // Shorter sounds are not taken for speech when nothing can tell.
  UNHEARD_SOUND_MS: 400,
  // An echo is over when Loore's sound is. A sound that begins this long after
  // it, or lasts this much longer, is the person, also when they answer in
  // Loore's own words ("relief or guilt?" - "Guilt.").
  ECHO_BEGINS_MS: 100,
  ECHO_LASTS_MS: 400,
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

export const SILENT_REPLY_TEXT = "Loore's voice is missing for now. "
  + 'You can read the answer here, and go on speaking.';

const newEntry = () => ({
  segments: [], // in the order they were said
  id: null, // in the thread
  saved: [], // the segments the thread has
  sentWords: 0, // how many words the last turn had
  owed: false, // its reply was dropped, so it has to be sent again
  unused: 0, // replies nobody heard: dropped, or "[listening]"
  listening: false, // the model waits for the rest
  silentSent: false,
  posting: null, // the turn on its way: {key, segments, trouble}
  kept: false, // closed: its recording was handed over
});

const newReply = (key) => ({
  key, id: null, text: '', parts: [], loaded: 0, played: 0, begun: false,
  begunAt: null, soundAt: null, done: false, error: null,
});

export function createEngine({
  clock, position = () => null, keyPrefix = '', parentId: startParent = null,
}) {
  let now = clock();
  let out = [];

  let muted = false;
  let microphone = true;
  let wordless = 0; // sounds without a word while Loore spoke
  let offlineSince = null;
  let lastOffline = null; // the break before: {since, until}
  let quieter = false;

  let voice = false;
  let voiceSince = now;
  let voiceEndedAt = now;
  let lastWordAt = 0;
  let lastActivity = now;

  let current = 1;
  const segments = new Map();

  let parentId = startParent;
  let entry = newEntry();
  let reply = null;
  let lastReply = null;
  let turns = 0;

  let note = null; // what went wrong with the last reply
  let ending = null;
  let over = null;

  const command = (type, data = {}) => { out.push({ type, ...data }); };
  const loose = () => [...segments.values()].filter((s) => !s.closed);

  // ── The entry's words ──────────────────────────────────────────────────

  // A segment's own words: without what Loore was saying at its start.
  const ownWords = (segment) => (
    segment.spoken ? withoutEcho(segment.text, segment.spoken) : segment.text.trim());

  const textOf = (numbers) => numbers
    .map((n) => ownWords(segments.get(n))).filter(Boolean).join(' ');

  // Sounds of thinking are written down but don't ask for a reply.
  const countWords = (numbers) => numbers.reduce((sum, n) => (
    sum + wordsOf(ownWords(segments.get(n))).filter((w) => !onlyHesitation(w)).length), 0);

  const hasNewWords = () => countWords(entry.segments) > entry.sentWords;

  // ── Time ───────────────────────────────────────────────────────────────

  // Sound that holds no words: a fan that was switched on, a street.
  const isNoise = () => voice && offlineSince === null
    && now - Math.max(voiceSince, lastWordAt) > RULES.NOISE_MS;

  // Since when the person has said nothing.
  const quietSince = () => {
    if (!voice) return voiceEndedAt;
    return isNoise() ? Math.max(voiceSince, lastWordAt) : now;
  };
  const quietFor = () => now - quietSince();

  // The segment's words may still come.
  const isWaiting = (segment, patience) => {
    if (segment.closed || segment.final) return false;
    if (segment.committedAt === null) return !isNoise();
    if (!ending && segment.wordAt > segment.committedAt && now - segment.wordAt
        >= (/[.?!…]["”’)]*$/.test(segment.text) ? RULES.SENTENCE_END_MS : RULES.LAST_WORD_MS)) {
      return false;
    }
    if (patience) return now - segment.committedAt < patience;
    if (offlineSince === null) return now - segment.committedAt < RULES.LAST_WORDS_MS;
    return now - offlineSince < RULES.OFFLINE_MS
      || now - segment.committedAt < RULES.PAUSE_MS;
  };

  const isLongEnough = (segment) => hasWords(segment.text)
    || (segment.endedAt ?? now) - segment.startedAt >= RULES.UNHEARD_SOUND_MS;

  // Not one word since the commit, and that for so long: the connection
  // has stopped, though nothing says so yet, and what came before may be
  // half a sentence.
  const isLate = (segment) => segment.committedAt !== null
    && segment.wordAt <= segment.committedAt
    && now - segment.committedAt >= RULES.LAST_WORDS_MS;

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
  const beLouder = () => {
    if (!quieter) return;
    quieter = false;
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
    entry.segments.forEach((n) => { segments.get(n).closed = true; });
    if (numbers.length) command('recording', { entryId: entry.id, segments: numbers });
  };

  const startNextEntry = () => {
    keepRecording();
    parentId = reply.id;
    lastReply = reply;
    reply = null;
    quieter = false;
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
    entry.unused += 1;
    entry.owed = true;
  };

  const interrupt = (segment) => {
    const heard = charactersHeard(reply.text, reply.parts, position());
    command('silence');
    command('unfollow', { replyId: reply.id });
    command('stop', { replyId: reply.id, heard });
    reply.heard = heard;
    const agreed = loose().filter((s) => s.aside && s.number < segment.number
      && s.endedAt !== null && segment.startedAt - s.endedAt < 2 * RULES.ANSWER_MS);
    startNextEntry();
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

  // What a segment's words change.
  const judge = (segment) => {
    if (segment.closed || !hasWords(segment.text)) return;
    listenAlong(segment);
    const echo = !!segment.spoken && isEcho(segment.text, segment.spoken, segment.final);
    if (echo && outlastsLoore(segment)) {
      segment.spoken = null;
    } else if (echo) {
      segment.echo = true;
      if (segment.final) command('lessSensitive');
      return;
    }
    segment.echo = false;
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
      if (segment.aside) return;
      const together = !entry.kept
        && segment.startedAt < (reply.soundAt ?? now) + RULES.SAME_MOMENT_MS;
      if (together) {
        join(segment);
        dropReply();
      } else {
        interrupt(segment);
      }
    }
  };

  // ── The turn ───────────────────────────────────────────────────────────

  const sendTurn = (silent = false) => {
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
    entry.sentWords = countWords(numbers);
    entry.owed = false;
    entry.listening = false;
    entry.silentSent = silent;
    entry.posting = { key, segments: numbers, trouble: false, missing };
    reply = newReply(key);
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
    });
  };

  // What the thread doesn't have yet.
  const unsaved = () => {
    const saved = new Set(entry.saved);
    if (entry.posting && !entry.posting.trouble) {
      entry.posting.segments.forEach((n) => saved.add(n));
    }
    return entry.segments.filter((n) => !saved.has(n));
  };

  const finish = () => {
    // Also what was said last, when its words have not come in time.
    const isLost = (s) => isMissing(s) || (!s.final && isLongEnough(s));
    loose().filter((s) => isLost(s) && !s.aside && !s.echo).forEach(join);
    const numbers = unsaved();
    const text = textOf(numbers);
    const missing = numbers.some((n) => isLost(segments.get(n)));
    if (entry.id !== null) keepRecording();
    command('finish', {
      reason: ending.reason,
      message: ending.message || null,
      text: hasWords(text) && !onlyHesitation(text) ? text : null,
      parentId: entry.id ?? parentId,
      segments: numbers,
      missing,
    });
    over = { reason: ending.reason, message: ending.message || null };
    ending = null;
    voice = false;
  };

  const endCall = (reason, message = null) => {
    if (over || ending) return;
    if (speaking()) {
      const heard = charactersHeard(reply.text, reply.parts, position());
      command('silence');
      command('unfollow', { replyId: reply.id });
      command('stop', { replyId: reply.id, heard });
      reply.heard = heard;
      startNextEntry();
    } else if (reply) {
      // Its reply is written all the same, and stands in the thread.
      command('silence');
      if (reply.id !== null) command('unfollow', { replyId: reply.id });
    }
    ending = { reason, message, at: now };
    if (voice) { voice = false; voiceEndedAt = now; }
  };

  // ── What time decides ──────────────────────────────────────────────────

  const commitSegment = (segment) => {
    segment.committedAt = now;
    segment.endedAt = Math.min(now, quietSince());
    command('commit', { segment: segment.number });
    current = segment.number + 1;
    // The sound goes on (a noise): the next segment has begun.
    if (voice) openSegment();
  };

  function openSegment() {
    const segment = {
      number: current, startedAt: voiceSince, endedAt: null, committedAt: null, wordAt: 0,
      text: '', final: false, lost: false, closed: false, aside: false, echo: false,
      unheard: false, settled: false, from: null, fromCharacter: 0, spoken: null,
    };
    segments.set(current, segment);
    if (speaking()) listenAlong(segment);
    else if (lastReply && !lastReply.heard
        && segment.startedAt - lastReply.finishedAt < RULES.ECHO_BEGINS_MS) {
      segment.from = lastReply;
      segment.fromCharacter = Math.max(0, lastReply.text.length - 90);
      segment.spoken = lastReply.text.slice(segment.fromCharacter);
    }
    return segment;
  }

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
      if (now - (s.endedAt ?? now) < RULES.ANSWER_MS) join(s);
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

  // Loore's voice begins unless the person may be going on.
  const mayBegin = () => {
    if (voice && !isNoise()) return false;
    if (loose().some((s) => !entry.saved.includes(s.number)
        && isWaiting(s, RULES.NO_WORD_MS))) return false;
    const last = entry.segments[entry.segments.length - 1];
    const words = last ? ownWords(segments.get(last)) : '';
    return !(hasWords(words) && onlyHesitation(words) && quietFor() < RULES.HESITATION_MS);
  };

  const settle = () => {
    if (over) return;

    const open = segments.get(current);
    if (open && open.committedAt === null) {
      const enough = speaking() ? RULES.COMMIT_OVER_LOORE_MS : RULES.COMMIT_MS;
      const quiet = quietFor() >= enough && (!voice || hasWords(open.text));
      if (quiet || ending) commitSegment(open);
    }

    if (ending) {
      const waiting = loose().some((s) => isWaiting(s, RULES.ENDING_MS))
        || (entry.posting && !entry.posting.trouble);
      if (!waiting || now - ending.at >= RULES.ENDING_MS) finish();
      return;
    }

    if (reply && !reply.begun && reply.loaded && mayBegin()) {
      reply.begun = true;
      reply.begunAt = now;
      command('begin', { replyId: reply.id });
    }

    if (speaking()) loose().filter((s) => !s.final).forEach(listenAlong);
    if (reply && offlineSince !== null && voice
        && now - voiceSince >= RULES.UNHEARD_SPEECH_MS) {
      const segment = segments.get(current);
      if (speaking()) {
        interrupt(segment);
      } else {
        join(segment);
        dropReply();
      }
    }
    if (quieter && speaking()) {
      const undecided = loose().some((s) => !s.aside && !s.echo && isWaiting(s, RULES.NO_WORD_MS));
      if (voice ? isNoise() : !undecided) beLouder();
    }
    if (speaking() && now - (reply.soundAt ?? now) >= RULES.KEEP_MS) keepRecording();

    const heardAll = !loose().some((s) => !s.aside && !s.echo && isWaiting(s));
    if (!reply && !entry.posting && heardAll) {
      const lost = loose().some((s) => isMissing(s) && !s.unheard && s.committedAt !== null);
      const pause = entry.unused >= RULES.MAX_DROPPED ? RULES.LONG_PAUSE_MS : RULES.PAUSE_MS;
      const said = countWords(entry.segments) > 0;
      if (((entry.owed && said) || hasNewWords() || lost) && quietFor() >= pause) {
        sendTurn();
      } else if (entry.listening && !entry.silentSent && !muted && microphone
          && quietFor() >= RULES.SILENT_MS) {
        sendTurn(true);
      }
    }

    // Without the transcription there are no words, but somebody speaks.
    if (voice && offlineSince !== null) lastActivity = now;
    const busy = entry.posting ? !entry.posting.trouble : !!reply;
    if (!busy && now - lastActivity >= RULES.NOBODY_SPOKE_MS) {
      endCall('quiet');
      settle();
    }
  };

  // ── Events ─────────────────────────────────────────────────────────────

  // The thread has the entry as it was sent.
  const entrySaved = ({ entryId, text }) => {
    const numbers = entry.posting.segments;
    entry.id = entryId;
    entry.saved = numbers;
    entry.posting = null;
    numbers.forEach((n) => { segments.get(n).unheard = false; });
    if (!text) return;
    // Its words from the recording, for all of its segments: what the
    // transcription still says of them would double them.
    numbers.forEach((n, i) => {
      Object.assign(segments.get(n), {
        text: i === 0 ? text : '', spoken: null, from: null, settled: true,
      });
    });
    entry.sentWords = countWords(numbers);
  };

  const isCurrent = (event) => !!reply && reply.id !== null && reply.id === event.replyId;

  const events = {
    sound({ since = 0 }) {
      if (muted || !microphone || ending || voice) return;
      voice = true;
      voiceSince = now - since;
      if (!segments.get(current)) openSegment();
      if (speaking()) beQuieter();
    },
    silence({ since = 0 }) {
      if (!voice) return;
      voice = false;
      voiceEndedAt = Math.max(voiceSince, now - since);
    },
    words({ segment: number, text, final = false, lost = false }) {
      const segment = segments.get(number);
      if (!segment || segment.closed || segment.settled || (segment.final && !final)) return;
      // Words of the sound that goes on now show that it is speech.
      if (number === current && wordsOf(text).length > wordsOf(segment.text).length) {
        lastWordAt = now;
      }
      if (text !== segment.text) segment.wordAt = now;
      segment.text = String(text || '');
      if (final) segment.final = true;
      if (final && !lost) segment.unheard = false;
      if (lost) segment.lost = true;
      if (final && !lost && segment.from && !hasWords(segment.text)) {
        wordless += 1;
        if (wordless >= RULES.WORDLESS) command('lessSensitive');
      }
      // Its recording is on its way to be transcribed: that brings them.
      if (entry.posting && entry.posting.missing
        && entry.posting.segments.includes(number)) return;
      judge(segment);
    },
    offline() {
      if (offlineSince !== null) return;
      offlineSince = lastOffline && now - lastOffline.until < RULES.BACK_MS
        ? lastOffline.since : now;
    },
    online() {
      if (offlineSince === null) return;
      lastOffline = { since: offlineSince, until: now };
      offlineSince = null;
      // The kept sound is on its way: its words may take as long as ever.
      loose().forEach((s) => { if (!s.final && s.committedAt !== null) s.committedAt = now; });
    },
    microphone({ ok }) {
      microphone = !!ok;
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
    answered({ key, entryId, replyId, text }) {
      if (!entry.posting || entry.posting.key !== key) return;
      entrySaved({ entryId, text });
      if (reply && reply.key === key) {
        reply.id = replyId;
        if (!ending) command('follow', { replyId });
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
    refused({ key, message, ends, entryId = null }) {
      if (!entry.posting || entry.posting.key !== key) return;
      if (entryId !== null) entrySaved({ entryId });
      else entry.posting = null;
      if (reply && reply.key === key) reply = null;
      if (ends) endCall('refused', message);
      else note = message;
    },
    text(event) { if (isCurrent(event)) reply.text = event.text || ''; },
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
    },
    done(event) {
      if (!isCurrent(event)) return;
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
    end({ reason = 'person', message = null }) { endCall(reason, message); },
    leave() {
      if (over) return;
      endCall('leave');
      ending.reason = 'leave';
      finish();
    },
    tick() {},
  };

  const handle = (event) => {
    out = [];
    now = clock();
    if (!events[event.type]) return out;
    if (over) {
      // The last turn's answer, after the call: its recording can go, and
      // the thread is known.
      if (entry.posting && entry.posting.key === event.key && event.entryId) {
        entrySaved(event);
        if (reply) reply.id = event.replyId ?? null;
        keepRecording();
      }
      return out;
    }
    events[event.type](event);
    settle();
    return out;
  };

  // ── What the page shows ────────────────────────────────────────────────

  const state = () => {
    if (over) return 'ended';
    if (ending) return 'ending';
    if (!microphone) return 'no-microphone';
    if ((offlineSince !== null && now - offlineSince >= RULES.RECONNECTING_AFTER_MS)
        || (entry.posting && entry.posting.trouble)) return 'reconnecting';
    if (muted) return 'muted';
    if (speaking()) return 'speaking';
    if (reply || entry.posting) return 'thinking';
    return 'listening';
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
      words: speaking() ? null : words || null,
      loore: speaking()
        ? sentenceOf(reply, charactersHeard(reply.text, reply.parts, position())) : said,
      note,
      over,
      // Where the thread opens: the newest node this call made.
      node: (reply && reply.id) ?? entry.id ?? (lastReply ? lastReply.id : null),
    };
  };

  return { handle, view };
}
