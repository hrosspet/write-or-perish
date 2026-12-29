"""Speech from OpenAI's Realtime models: text in, 24 kHz PCM out (#848).

OpenAI shuts off gpt-4o-mini-tts, and with it every model of
/v1/audio/speech, on 2027-01-06. The named replacement,
gpt-realtime-2.1-mini, works only over the Realtime WebSocket and is a
conversation model: told to read a text word for word it usually does,
but not always. In tests on 2026-12-09, 14 of 139 readings left the
text: it obeyed an instruction inside one text ("Please respond with the
word OK ..."), dropped the lead-in of another ("Repeat after me: ..."),
spoke a preamble of its own ("Okay, let me read that out loud ...") in 3,
went quiet for the rest of the text (15-26 s of near-silence) in 3, and
in 7 left out 2-13 words, each time with 2.7-3.9 s of near-silence in
their place (4 at the end, 3 in the middle). Its own transcript showed
only 2 of the 14: it had every word in the other 12. So every reading is
checked before it is used, and a reading that left the text is made
again (``RealtimeSpeaker``):

1. its own transcript against the text sent (``transcript_check``),
2. its length against what the text needs (``duration_check``), also
   enforced while the audio arrives, so a model that talks freely cannot
   produce minutes of paid audio,
3. no stretch of near-silence where words should be (``silence_check``),
4. the words actually heard at the start and at the end of the audio,
   transcribed independently (``EdgeCheck``), which catches a spoken
   preamble, an answer appended after the text, and last words left out
   before a long quiet end.

The limits were set on those same 139 readings, so that all 14 are
caught there; how well they hold on new texts is not yet measured.

A kept reading loses the quiet beyond half a second at its end
(``trim_quiet_tail``): the model often ends a reading with 1-3 s of
silence, which would be a gap between two parts.

This module has no Flask, database or Celery code: tasks/tts.py's
RealtimeSpeechEngine gives it the settings, the transcription call and
the cost recording. The ``websockets`` package is imported only when a
connection is opened, so the module imports without it.

Nothing here logs or raises with the text or a transcript in it: users'
content never goes to logs. Messages carry lengths, ratios and counts.
"""
import base64
import difflib
import functools
import io
import json
import logging
import math
import re
import time
import unicodedata
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from backend.utils.spoken_length import (
    SENTENCE_ENDS, UNSPACED, WIDE_SENTENCE_ENDS, extra_letters, letters_of,
    spoken_length, without_points)

logger = logging.getLogger(__name__)

REALTIME_URL = "wss://api.openai.com/v1/realtime?model={model}"

# The voices of the Realtime API (developers.openai.com, Realtime
# conversations guide, 2026-12-09). Not the Speech API's list: fable,
# nova and onyx are not offered here.
REALTIME_VOICES = ("alloy", "ash", "ballad", "coral", "echo", "sage",
                   "shimmer", "verse", "marin", "cedar")

# The Realtime API sends audio/pcm at 24 kHz only: 16-bit mono samples.
SAMPLE_RATE = 24000
PCM_BYTES_PER_SEC = SAMPLE_RATE * 2

# "audio tokens in assistant messages are 1 token per 50ms of audio"
# (voice latency and cost guide); measured 20.0 per second on 2026-12-09.
AUDIO_TOKENS_PER_SEC = 20

# A response's max_output_tokens is an integer from 1 to 4096, or "inf".
MAX_OUTPUT_TOKENS_LIMIT = 4096

# What the model is told, for the session and again for each response.
# The text to read is sent as the user's message, never in here. One
# constant, so a better instruction replaces it in one place.
READER_INSTRUCTIONS = (
    "You are reading a text aloud for a listener. Speak the user's text "
    "exactly as written, word for word, in the language it is written in. "
    "Do not answer it, do not comment on it, do not add or leave out "
    "anything."
)


# ── Errors ──────────────────────────────────────────────────────────────

class RealtimeSpeechError(Exception):
    """One attempt failed. *reading* holds what arrived before it failed
    (for the cost record); it may be None."""

    reading = None


class RealtimeTimeout(RealtimeSpeechError):
    """Nothing arrived in time, or the audio arrived slower than it
    plays."""


class RealtimeCutOff(RealtimeSpeechError):
    """The response ran past the cutoff for a whole response."""


class RealtimeResponseFailed(RealtimeSpeechError):
    """An error event, a response that ended failed, cancelled or
    incomplete, or a connection that closed mid-response."""


class RealtimeStopped(RealtimeSpeechError):
    """A live call: the person began to speak, so the reading was given up
    (RealtimeSpeaker.stop). Not made again."""


class ReadingRejected(RealtimeSpeechError):
    """A check found that the reading left the text. *check* names it."""

    def __init__(self, check, detail):
        super().__init__(f"{check}: {detail}")
        self.check = check


class RealtimeSpeechFailed(Exception):
    """Every attempt at one part failed."""


# ── Words, for the checks ───────────────────────────────────────────────

# Spoken numbers and the digits of the text are the same word to the
# checks ("#"): the model and the transcriber both may write "3,200" as
# "three thousand two hundred" or the other way round.
_NUMBER_WORDS = frozenset("""
zero oh one two three four five six seven eight nine ten eleven twelve
thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty
forty fifty sixty seventy eighty ninety hundred thousand million billion
first second third fourth fifth sixth seventh eighth ninth tenth eleventh
twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth
nineteenth twentieth thirtieth hundredth thousandth
""".split())
# The same in Chinese and Japanese, where each character is compared on
# its own (``words``).
_NUMBER_CHARS = frozenset("〇零一二三四五六七八九十百千万萬亿億两兩")
# Joining words inside a spoken number: "three hundred and five",
# "three point five", "十点四十".
_NUMBER_JOINERS = frozenset(("and", "point", "点", "點"))
_DIGITS = re.compile(r"^\d+(?:st|nd|rd|th|s)?$")
# Symbols a reader says as a word.
_SYMBOL_WORDS = {"%": " percent ", "&": " and ", "+": " plus ",
                 "=": " equals ", "@": " at ", "€": " euro ",
                 "$": " dollar ", "£": " pound "}
_WORD = re.compile(r"[^\W_]+")
# A word in a script that divides its words by spaces, or one character of
# a script that does not.
_UNIT = re.compile(rf"{UNSPACED.pattern}|(?:(?!{UNSPACED.pattern})[^\W_])+")


def words(text):
    """*text* as the checks compare it: case-folded words without accents,
    punctuation or markdown; apostrophes dropped ("can't" is "cant");
    symbols as their spoken word; every number, in digits or in words, as
    one "#". Chinese, Japanese, Korean and Thai are compared character by
    character: their words are not divided, or not by everybody in the
    same way, and one clause would be one word (``_in_words`` says what
    such a character is worth)."""
    t = unicodedata.normalize("NFKD", (text or "").casefold())
    # Accents, and the vowel signs of Hindi or Thai, which are no letters
    # to a pattern and would divide a word.
    t = unicodedata.normalize("NFC", "".join(
        c for c in t if not unicodedata.category(c).startswith("M")))
    for symbol, word in _SYMBOL_WORDS.items():
        t = t.replace(symbol, word)
    t = t.replace("'", "").replace("’", "")
    out = []
    for w in _UNIT.findall(t):
        out.append("#" if (_DIGITS.match(w) or w in _NUMBER_WORDS
                           or w in _NUMBER_CHARS) else w)
    merged = []
    for i, w in enumerate(out):
        if (w in _NUMBER_JOINERS and merged and merged[-1] == "#"
                and i + 1 < len(out) and out[i + 1] == "#"):
            continue
        if w == "#" and merged and merged[-1] == "#":
            continue
        merged.append(w)
    return merged


# An English word and its space, in letters: what one word is worth.
_LETTERS_PER_WORD = 6


def _in_words(units):
    """How many words *units* (of ``words``) are worth: one each, but for
    the characters of a script compared character by character, which
    count by how long they take to say. The limits of the checks are
    numbers of words."""
    return round(sum(letters_of(u) / _LETTERS_PER_WORD
                     if len(u) == 1 and UNSPACED.match(u) else 1
                     for u in units), 3)


def _first(units, room):
    """The first of *units*, until they are worth *room* words."""
    worth = 0
    for n, unit in enumerate(units):
        if worth >= room:
            return units[:n]
        worth += _in_words([unit])
    return units


@functools.lru_cache(maxsize=8192)
def _chinese_script(char):
    """1 for a character only the traditional script has, -1 for one only
    the simplified has, 0 for one of both (or of neither). Told by the
    character sets made for the two."""
    def has(charset):
        try:
            char.encode(charset)
        except UnicodeEncodeError:
            return False
        return True
    return has("big5") - has("gb2312") if char > "\u2e80" else 0


def _in_one_script(expected, heard):
    """The two unit lists, comparable when one is written in traditional
    Chinese and the other in simplified (as the transcriber wrote a
    reading of a traditional text): then the characters that only one of
    the scripts has count as the same. Everything else, Japanese too,
    stays as it is."""
    sides = [sum(_chinese_script(u) for u in units if len(u) == 1)
             for units in (expected, heard)]
    if sides[0] * sides[1] >= 0:
        return expected, heard
    return tuple([("繁" if len(u) == 1 and _chinese_script(u) else u)
                  for u in units] for units in (expected, heard))


def speakable_chars(text):
    """The length of *text*'s words joined by single spaces: the part a
    reader says. Markdown, table rules and emoji do not count. In Latin
    letters: a character of a script that takes longer to say counts for
    more (utils/spoken_length.py)."""
    text = without_points(unicodedata.normalize("NFC", text or ""))
    found = _WORD.findall(text)
    return (sum(len(w) for w in found) + max(len(found) - 1, 0)
            + extra_letters("".join(found)))


def digit_count(text):
    return sum(c.isdigit() for c in (text or ""))


# A number written in groups, "1,234,567" or "1 234 567" (the space may be
# a narrow or a no-break one).
_GROUPED = re.compile(
    "(?<![\\d.,])\\d{1,3}(?:[.,'’ \u00a0\u202f]\\d{3})+(?!\\d)")
_NUMBER = re.compile(r"\d+")


def _grouped_digits(text):
    return sum(digit_count(n) for n in _GROUPED.findall(text or ""))


def _silent_zeros(text):
    """The zeros at the end of *text*'s numbers: "2,000,000" is said in
    two words."""
    text = _GROUPED.sub(
        lambda m: re.sub(r"\D", "", m.group()), text or "")
    return sum(len(n) - len(n.rstrip("0")) for n in _NUMBER.findall(text))


# Where a reader makes a pause: the end of a line, of a sentence (not
# after the number of a list's item, "1. ").
_PAUSE = re.compile(
    rf"\n\s*(?=\S)|(?<!\d)[{re.escape(SENTENCE_ENDS)}](?=[ \t]+\S)"
    rf"|[{WIDE_SENTENCE_ENDS}](?=[^\s{WIDE_SENTENCE_ENDS}])")
# INTRODUCED HEURISTIC. The pace was measured on prose, which has a
# sentence end about every LETTERS_PER_PAUSE letters (the pauses are in
# it). A list or a row of very short sentences has more of them: each
# further one takes 0.6 s in a list (six lines like "- Tea" and "- Two
# lamps": 5.9 s, 2.7 s by their letters alone) and up to PAUSE_SECS
# between questions ("Why? Why not? Why now?").
LETTERS_PER_PAUSE = 60
PAUSE_SECS = 1.2


def _pause_seconds(text):
    pauses = len(_PAUSE.findall((text or "").strip()))
    return max(pauses - speakable_chars(text) / LETTERS_PER_PAUSE,
               0) * PAUSE_SECS


# ── Check results ───────────────────────────────────────────────────────

@dataclass
class CheckResult:
    """Whether a reading passed one check; *metrics* holds numbers only."""
    check: str
    passed: bool
    metrics: dict = field(default_factory=dict)

    def describe(self):
        shown = ", ".join(f"{k}={v}" for k, v in self.metrics.items())
        return f"{self.check} {'passed' if self.passed else 'failed'} ({shown})"


@dataclass
class CheckSettings:
    """The thresholds of the checks (config.py, TTS_READ_CHECK_*)."""
    transcript_min_ratio: float = 0.9
    transcript_max_run: int = 6
    secs_per_char: float = 0.0665
    digit_extra_chars: float = 4.0
    grouped_digit_extra_chars: float = 7.0
    min_fraction: float = 0.6
    max_multiple: float = 1.8
    floor_secs: float = 8.0
    max_quiet_secs: float = 5.0
    max_inner_quiet_secs: float = 2.5
    edge: bool = True
    edge_secs: float = 6.0
    edge_words: int = 8
    edge_max_extra: int = 2
    edge_min_match: float = 0.5
    edge_min_words: int = 4
    edge_tail_quiet_secs: float = 2.5
    edge_tail_max_skipped: int = 1


# ── Quiet audio ─────────────────────────────────────────────────────────
# A 100 ms window is quiet when its RMS is at most QUIET_RMS (about -30
# dBFS; speech measured 3,000-5,000 RMS, the model's silence 50-900).
QUIET_WINDOW_SECS = 0.1
QUIET_RMS = 1000
# What a kept reading keeps of the quiet at its end.
KEEP_QUIET_TAIL_SECS = 0.5


def _window_rms(pcm):
    import numpy as np
    samples = np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 2)
    w = int(SAMPLE_RATE * QUIET_WINDOW_SECS)
    n = len(samples) // w
    out = []
    # 200 windows at a time: a long part as 64-bit numbers takes 100 MB.
    for row in range(0, n, 200):
        frames = samples[row * w:min(n, row + 200) * w].astype(np.float64)
        out += np.sqrt((frames.reshape(-1, w) ** 2).mean(axis=1)).tolist()
    return out


def quiet_stretches(pcm):
    """(longest quiet stretch, quiet at the end), in seconds."""
    longest, _inner, tail = quiet_profile(pcm)
    return longest, tail


def quiet_profile(pcm):
    """(longest quiet stretch anywhere, longest that does not reach the
    end, quiet at the end), in seconds."""
    longest = inner = run = 0
    for rms in _window_rms(pcm):
        if rms <= QUIET_RMS:
            run += 1
            longest = max(longest, run)
        else:
            inner = max(inner, run)
            run = 0
    return (longest * QUIET_WINDOW_SECS, inner * QUIET_WINDOW_SECS,
            run * QUIET_WINDOW_SECS)


def silence_check(pcm, settings):
    """Fails a reading with near-silence where words should be: words the
    model left out of its audio while its own transcript has them all.

    - Quiet of ``max_inner_quiet_secs`` or longer before the end (the
      model said nothing for a few words, then went on). Correct readings
      of 2026-12-09: 1.9 s at most inside a reading; the three drops in
      the middle: 3.2-3.9 s.
    - Quiet of ``max_quiet_secs`` or longer anywhere, the end included
      (the audio went silent for the rest of the text: 15.6-26.1 s in
      three readings). Correct readings end with up to 2.8 s of quiet,
      3.5 s after a one-word text, so quiet alone cannot tell a reading
      that dropped its last words; the edge check looks at that
      (``edge_tail_quiet_secs``)."""
    longest, inner, tail = quiet_profile(pcm)
    passed = (longest < settings.max_quiet_secs
              and inner < settings.max_inner_quiet_secs)
    return CheckResult("silence", passed, {
        "longest_quiet": round(longest, 1), "inner_quiet": round(inner, 1),
        "quiet_tail": round(tail, 1)})


def trim_quiet_tail(pcm):
    """*pcm* without the quiet beyond KEEP_QUIET_TAIL_SECS at its end."""
    _, tail = quiet_stretches(pcm)
    cut = tail - KEEP_QUIET_TAIL_SECS
    if cut <= 0:
        return bytes(pcm)
    return bytes(pcm[:len(pcm) - int(round(cut * SAMPLE_RATE)) * 2])


def transcript_check(sent, transcript, settings):
    """The model's own transcript against the text sent. Fails when the
    word sequences match less than ``transcript_min_ratio`` (difflib's
    ratio: twice the matching words over both counts), or when one run of
    words added, left out or replaced is ``transcript_max_run`` or longer,
    which an answer appended to a long part shows even when the ratio
    stays high. A reading with no transcript fails: it cannot be checked."""
    expected = words(sent)
    if transcript is None:
        return CheckResult("transcript", False, {"transcript": "missing"})
    expected, heard = _in_one_script(expected, words(transcript))
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    ratio = matcher.ratio() if (expected or heard) else 1.0
    longest = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            longest = max(longest, _in_words(expected[i1:i2]),
                          _in_words(heard[j1:j2]))
    passed = (ratio >= settings.transcript_min_ratio
              and longest < settings.transcript_max_run)
    return CheckResult("transcript", passed, {
        "ratio": round(ratio, 4), "longest_run": longest,
        "text_words": len(expected), "spoken_words": len(heard)})


def expected_seconds(sent, settings):
    """How long a reading of *sent* lasts at the measured pace: speakable
    characters (in Latin letters, whatever the script), each digit
    counting ``digit_extra_chars`` more (numbers take longer to say than
    to write), times ``secs_per_char``."""
    chars = speakable_chars(sent) + settings.digit_extra_chars * digit_count(sent)
    return chars * settings.secs_per_char


def duration_bounds(sent, settings):
    """(shortest, longest) seconds a reading of *sent* may last. Short
    texts are read much slower per character, hence the floor in seconds
    on top of the multiple. The two ends are not one estimate: the zeros
    of a round number take no time ("2,000,000"), the digits of one with
    all its places take more than a digit alone ("1,234,567" is said in
    75 letters), and a list has a pause after every line."""
    expected = expected_seconds(sent, settings)
    least = expected - (_silent_zeros(sent) * settings.digit_extra_chars
                        * settings.secs_per_char)
    most = expected + (_grouped_digits(sent) * settings.secs_per_char * (
        settings.grouped_digit_extra_chars - settings.digit_extra_chars))
    longest = max(most * settings.max_multiple, most + settings.floor_secs)
    return least * settings.min_fraction, longest + _pause_seconds(sent)


def duration_check(sent, seconds, settings):
    shortest, longest = duration_bounds(sent, settings)
    expected = expected_seconds(sent, settings)
    return CheckResult("duration", shortest <= seconds <= longest, {
        "seconds": round(seconds, 2), "expected": round(expected, 2),
        "shortest": round(shortest, 2), "longest": round(longest, 2)})


def max_output_tokens(sent, settings):
    """The response's token cap: the audio of the longest allowed reading
    at 20 tokens a second, plus its text (the transcript and the
    model's reasoning: at most 0.67 tokens a character measured, about
    1.6 in Chinese; one a letter allowed, spoken_length) and 400 to
    spare. "inf" when that is above the API's limit of 4096: then only
    the length guard on the arriving audio stops a reading that runs
    on."""
    _, longest = duration_bounds(sent, settings)
    cap = math.ceil(AUDIO_TOKENS_PER_SEC * longest + spoken_length(sent)
                    + 400)
    return cap if cap <= MAX_OUTPUT_TOKENS_LIMIT else "inf"


# ── The edge check: what is heard at the start and at the end ──────────

def pcm_to_wav(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


# How many words past the compared ones the text window reaches: the
# transcriber now and then leaves out a few words at an edge, and the
# model sometimes does (see edge_tail_quiet_secs); the heard words must
# still find their place.
EDGE_WINDOW_SLACK = 12
# Words are compared by their first letters only, so that "title" and
# "titles", "store" and "stored" (the transcriber's spelling of a file
# name) count as the same word.
EDGE_WORD_LETTERS = 5
# A clip cut out of a longer reading tells nothing when fewer words than
# this are left after the cut word is dropped (the transcriber made one
# token of a spoken session id); that edge passes. Quiet audio, where
# the transcriber invents words in another language, is the silence
# check's to find.
EDGE_MIN_HEARD = 3


def _edge_compare(heard, expected, settings, at_end):
    """Where the heard words of one edge meet the text: words heard
    before the text begins (*extra*), words of the text not heard at its
    start (*skipped*: a metric only, since the transcriber leaves words
    out too, and a reading that skips text is the own-transcript check's
    to find), and the share of the heard words (up to ``edge_words``)
    found among the text's first words. At the end the same, counted
    from the last word."""
    expected, heard = _in_one_script(expected, heard)
    if at_end:
        heard, expected = heard[::-1], expected[::-1]
    head = [w[:EDGE_WORD_LETTERS] for w in _first(heard, settings.edge_words)]
    window = [w[:EDGE_WORD_LETTERS] for w in _first(
        expected, min(_in_words(head), settings.edge_words)
        + settings.edge_max_extra + EDGE_WINDOW_SLACK)]
    matcher = difflib.SequenceMatcher(None, head, window, autojunk=False)
    # A single character of a script compared by characters is in any two
    # texts: only a word's worth in a row is a place in the text.
    blocks = [b for b in matcher.get_matching_blocks()
              if b.size and _in_words(head[b.a:b.a + b.size]) >= 1]
    if not head:
        return {"extra": 0, "skipped": _in_words(window), "match": 0.0}
    if not blocks:
        return {"extra": _in_words(head), "skipped": _in_words(window),
                "match": 0.0}
    return {"extra": _in_words(head[:blocks[0].a]),
            "skipped": _in_words(window[:blocks[0].b]),
            "match": round(sum(_in_words(head[b.a:b.a + b.size])
                               for b in blocks) / _in_words(head), 3)}


def _without_cut_word(units):
    """*units* of a clip without the first word, which the clip's
    boundary cut."""
    return units[len(_first(units, 1)):]


class EdgeCheck:
    """The words heard in the first and the last ``edge_secs`` of a
    reading, transcribed independently, against the first and the last
    words of the text. Made for a spoken preamble or an answer after the
    text, which the model's own transcript can leave out, and for last
    words the model left out: when a reading ends in
    ``edge_tail_quiet_secs`` or more of quiet, more than
    ``edge_tail_max_skipped`` of the text's last words missing from the
    end clip fail it. Without the quiet, missing last words are not
    counted: the transcriber itself often leaves out the last words of
    audio that ends without a pause.

    *transcribe(wav_bytes)* returns the text heard; it runs in this
    check's threads, so it must not touch the database. Each clip's
    seconds are kept in the run's ``clip_seconds`` for the cost record,
    which the caller writes from its own thread. A clip that cannot be
    transcribed (an error, a timeout) does not fail the reading: the
    other checks have passed, and the speech should not stop because
    the checker is down. That is logged as a warning.

    Replaceable: anything with ``begin(sent, expected_secs)`` returning
    an object with ``feed(pcm)`` and ``finish(pcm)`` (a CheckResult)
    and ``clip_seconds`` can stand in."""

    def __init__(self, transcribe, settings, executor=None):
        self._transcribe = transcribe
        self._settings = settings
        self._executor = executor or ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="speech-check")
        self._own_executor = executor is None

    def begin(self, sent, expected_secs):
        return _EdgeRun(self, sent, expected_secs)

    def close(self):
        if self._own_executor:
            self._executor.shutdown(wait=False, cancel_futures=True)


class _EdgeRun:
    # Two separate clips are cut only when the audio is at least this much
    # longer than both together; below that one clip of the whole reading.
    SPLIT_MARGIN_SECS = 2.0

    def __init__(self, check, sent, expected_secs):
        self._check = check
        self._settings = check._settings
        self._expected_words = words(sent)
        self._clip_bytes = int(self._settings.edge_secs * SAMPLE_RATE) * 2
        self._split = expected_secs > (2 * self._settings.edge_secs
                                       + self.SPLIT_MARGIN_SECS)
        self._start = None
        self.clip_seconds = []

    def _submit(self, pcm):
        self.clip_seconds.append(len(pcm) / PCM_BYTES_PER_SEC)
        return self._check._executor.submit(
            self._check._transcribe, pcm_to_wav(pcm))

    def feed(self, pcm):
        """Audio so far: the start clip goes out as soon as it is there,
        while the rest of the reading is still being made."""
        if (self._split and self._start is None
                and len(pcm) >= self._clip_bytes):
            self._start = self._submit(bytes(pcm[:self._clip_bytes]))

    def finish(self, pcm, timeout=20.0):
        s = self._settings
        if _in_words(self._expected_words) < s.edge_min_words:
            return CheckResult("edge", True, {"skipped": "short text"})
        pcm = bytes(pcm)
        whole = len(pcm) <= 2 * self._clip_bytes + int(
            self.SPLIT_MARGIN_SECS * PCM_BYTES_PER_SEC)
        try:
            if whole:
                heard = self._submit(pcm).result(timeout=timeout)
                start_words = end_words = words(heard)
            else:
                if self._start is None:
                    self._start = self._submit(pcm[:self._clip_bytes])
                end = self._submit(pcm[-self._clip_bytes:])
                # The clip boundaries cut a word: the last word of the
                # start clip and the first of the end clip are dropped.
                start_words = _without_cut_word(words(
                    self._start.result(timeout=timeout))[::-1])[::-1]
                end_words = _without_cut_word(
                    words(end.result(timeout=timeout)))
        except Exception as e:  # noqa: BLE001 - the check is unavailable
            logger.warning("Speech edge check unavailable (%s); the reading "
                           "is kept on the other checks", type(e).__name__)
            return CheckResult("edge", True, {"unavailable": type(e).__name__})
        head = _edge_compare(start_words, self._expected_words, s, False)
        tail = _edge_compare(end_words, self._expected_words, s, True)
        # A reading that ends in long quiet may have dropped its last
        # words (the model went quiet instead of saying them): then the
        # end clip must have heard them.
        _, _, quiet_tail = quiet_profile(pcm)
        ends_quiet = quiet_tail >= s.edge_tail_quiet_secs

        def ok(m, heard, at_end=False):
            if (at_end and ends_quiet
                    and m["skipped"] > s.edge_tail_max_skipped):
                return False
            if not whole and _in_words(heard) < EDGE_MIN_HEARD:
                return True
            return (m["extra"] <= s.edge_max_extra
                    and m["match"] >= s.edge_min_match)

        passed = ok(head, start_words) and ok(tail, end_words, at_end=True)
        return CheckResult("edge", passed, {
            "start_extra": head["extra"], "start_skipped": head["skipped"],
            "start_match": head["match"], "start_heard": len(start_words),
            "end_extra": tail["extra"], "end_skipped": tail["skipped"],
            "end_match": tail["match"], "end_heard": len(end_words),
            "quiet_tail": round(quiet_tail, 1),
            "clips": len(self.clip_seconds)})


# ── One response over the WebSocket ─────────────────────────────────────

@dataclass
class Reading:
    """What one response delivered. *usage* is the model's own count
    (response.done); None when the response did not finish."""
    pcm: bytes = b""
    transcript: str = None
    usage: dict = None
    status: str = None
    first_audio_s: float = None
    total_s: float = None
    connect_s: float = None
    sent_chars: int = 0
    checks: list = field(default_factory=list)
    check_clip_seconds: list = field(default_factory=list)
    trimmed_s: float = 0.0

    @property
    def seconds(self):
        return len(self.pcm) / PCM_BYTES_PER_SEC

    def billed_usage(self):
        """The usage to record: the model's own, or, for a response that
        never reported it (it failed, was stopped, or the connection
        dropped), an estimate from what was sent and what arrived: the
        instructions and the text at 3 characters a token, the audio at
        20 tokens a second, and the transcript so far."""
        if self.usage:
            return self.usage, False
        text_in = math.ceil((len(READER_INSTRUCTIONS) * 2
                             + self.sent_chars) / 3)
        audio_out = round(self.seconds * AUDIO_TOKENS_PER_SEC)
        text_out = math.ceil(len(self.transcript or "") / 3)
        return {
            "input_tokens": text_in, "output_tokens": text_out + audio_out,
            "input_token_details": {"text_tokens": text_in,
                                    "audio_tokens": 0, "cached_tokens": 0},
            "output_token_details": {"text_tokens": text_out,
                                     "audio_tokens": audio_out},
        }, True


def default_connect(url, headers, open_timeout):
    """A WebSocket connection by the synchronous client of the
    ``websockets`` package (the Celery tasks and the threads that make
    speech are synchronous; the web process runs gevent, which patches
    the sockets and threads this client uses). Imported here, so the app
    imports without the package."""
    from websockets.sync.client import connect
    return connect(url, additional_headers=headers,
                   open_timeout=open_timeout, max_size=16 * 2 ** 20)


@dataclass
class Timeouts:
    """In the spirit of the Speech API call's (tasks/tts.py): 30 s
    without data, 1x realtime after 30 s, a cutoff for the whole
    response, plus the WebSocket's own connection timeout."""
    connect: float = 10.0
    idle: float = 30.0
    slow_check: float = 30.0
    slow_min_realtime: float = 1.0
    cutoff: float = 290.0
    # Realtime sessions end after 60 minutes; a connection is replaced
    # well before that.
    session_max: float = 50 * 60


# How often a reading of a live call looks whether it is to stop.
STOP_LOOK_SECS = 0.1


class RealtimeConnection:
    """One Realtime session: the WebSocket and its settings. Used for
    the parts of one speech job, one response at a time; each response
    is out of band (``conversation: "none"``), so an earlier part is not
    context for the next. The voice is fixed for the session."""

    def __init__(self, api_key, model, voice, timeouts, connect=None,
                 clock=time.monotonic):
        self._api_key = api_key
        self.model = model
        self.voice = voice
        self._timeouts = timeouts
        self._connect = connect or default_connect
        self._clock = clock
        self._ws = None
        self._opened_at = None
        self.connect_s = None
        # A live call: asked while a reading arrives; True gives it up.
        self.stop = None

    @property
    def is_open(self):
        return (self._ws is not None and self._clock() - self._opened_at
                < self._timeouts.session_max)

    def open(self):
        if self.is_open:
            return
        self.close()
        started = self._clock()
        try:
            self._ws = self._connect(
                REALTIME_URL.format(model=self.model),
                {"Authorization": f"Bearer {self._api_key}"},
                self._timeouts.connect)
        except TimeoutError as e:
            raise RealtimeTimeout(
                f"no connection within {self._timeouts.connect:.0f} s") from e
        except Exception as e:  # noqa: BLE001 - any failure to connect
            raise RealtimeResponseFailed(
                f"could not connect: {type(e).__name__}") from e
        self._opened_at = self._clock()
        self.connect_s = self._opened_at - started
        self._send({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "model": self.model,
                "output_modalities": ["audio"],
                "instructions": READER_INSTRUCTIONS,
                "audio": {
                    "input": {"turn_detection": None},
                    "output": {"format": {"type": "audio/pcm",
                                          "rate": SAMPLE_RATE},
                               "voice": self.voice},
                },
            },
        })

    def close(self):
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 - it is being dropped
                pass

    def _send(self, event):
        try:
            self._ws.send(json.dumps(event))
        except Exception as e:  # noqa: BLE001
            self.close()
            raise RealtimeResponseFailed(
                f"connection lost while sending: {type(e).__name__}") from e

    def read(self, sent, max_tokens, longest_secs, on_audio=None, mark=None):
        """One response reading *sent*; returns a Reading. Raises a
        RealtimeSpeechError (with the partial reading) when it fails; the
        connection is then closed, since a response may still be running
        on it."""
        connect_s, self.connect_s = self.connect_s, None
        reading = Reading(sent_chars=len(sent), connect_s=connect_s)
        try:
            self._read(reading, sent, max_tokens, longest_secs, on_audio,
                       mark)
        except RealtimeSpeechError as e:
            e.reading = reading
            self.close()
            raise
        return reading

    def _read(self, reading, sent, max_tokens, longest_secs, on_audio, mark):
        self._send({
            "type": "response.create",
            "response": {
                "conversation": "none",
                "output_modalities": ["audio"],
                "instructions": READER_INSTRUCTIONS,
                "max_output_tokens": max_tokens,
                "input": [{"type": "message", "role": "user",
                           "content": [{"type": "input_text",
                                        "text": sent}]}],
            },
        })
        response = _Response(self, reading, sent, longest_secs, on_audio,
                             mark)
        while not response.done:
            response.handle(self._next_event(response))

    def _next_event(self, response):
        """The next event of *response*, within the time limits."""
        t = self._timeouts
        elapsed = self._clock() - response.started
        if elapsed >= t.cutoff:
            self._cancel(response.id)
            raise RealtimeCutOff(f"response ran {elapsed:.0f} s")
        audio_s = len(response.pcm) / PCM_BYTES_PER_SEC
        if elapsed >= t.slow_check and audio_s < elapsed * t.slow_min_realtime:
            self._cancel(response.id)
            raise RealtimeTimeout(f"{audio_s:.1f} s of audio in {elapsed:.0f} s")
        wait = min(t.idle, t.cutoff - elapsed)
        try:
            raw = (self._ws.recv(timeout=wait) if self.stop is None
                   else self._recv_or_stop(wait, response))
        except RealtimeStopped:
            raise
        except TimeoutError as e:
            raise RealtimeTimeout(f"nothing received for {wait:.0f} s "
                                  f"({audio_s:.1f} s of audio so far)") from e
        except Exception as e:  # noqa: BLE001 - connection closed
            raise RealtimeResponseFailed(
                f"connection lost after {audio_s:.1f} s of audio: "
                f"{type(e).__name__}") from e
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as e:
            raise RealtimeResponseFailed("an event that is not JSON") from e

    def _recv_or_stop(self, wait, response):
        """The next message within *wait* seconds, looking for a stop
        every STOP_LOOK_SECS."""
        until = self._clock() + wait
        while True:
            if self.stop():
                self._cancel(response.id)
                raise RealtimeStopped("stopped")
            left = until - self._clock()
            if left <= 0:
                raise TimeoutError()
            try:
                return self._ws.recv(timeout=min(left, STOP_LOOK_SECS))
            except TimeoutError:
                continue

    def _cancel(self, response_id):
        """Ask the server to stop the response; the connection is closed
        after this anyway."""
        event = {"type": "response.cancel"}
        if response_id:
            event["response_id"] = response_id
        try:
            self._ws.send(json.dumps(event))
        except Exception:  # noqa: BLE001 - closed next
            pass


class _Response:
    """The events of one response, gathered into its Reading."""

    def __init__(self, connection, reading, sent, longest_secs, on_audio,
                 mark):
        self._conn = connection
        self.reading = reading
        self._sent_chars = len(sent)
        self._longest = longest_secs
        self._on_audio = on_audio
        self._mark = mark
        self.started = connection._clock()
        self.pcm = bytearray()
        self._transcript = []
        self.id = None
        self.done = False

    def handle(self, event):
        handler = {
            "response.created": self._created,
            "response.output_audio.delta": self._audio,
            "response.output_audio_transcript.delta": self._transcript_delta,
            "response.output_audio_transcript.done": self._transcript_done,
            "error": self._error,
            "response.done": self._done,
        }.get(event.get("type", ""))
        if handler is not None:
            handler(event)

    def _created(self, event):
        self.id = (event.get("response") or {}).get("id")

    def _audio(self, event):
        if not self.pcm and self._mark is not None:
            self._mark("tts_first_byte")
        if self.reading.first_audio_s is None:
            self.reading.first_audio_s = self._conn._clock() - self.started
        try:
            self.pcm.extend(base64.b64decode(event.get("delta") or ""))
        except (TypeError, ValueError) as e:
            raise RealtimeResponseFailed("audio that does not decode") from e
        self.reading.pcm = self.pcm
        if len(self.pcm) / PCM_BYTES_PER_SEC > self._longest:
            self._conn._cancel(self.id)
            raise ReadingRejected(
                "duration", f"over {self._longest:.1f} s of audio for "
                f"{self._sent_chars} characters; stopped")
        if self._on_audio is not None:
            self._on_audio(self.pcm)

    def _transcript_delta(self, event):
        self._transcript.append(event.get("delta") or "")
        self.reading.transcript = "".join(self._transcript)

    def _transcript_done(self, event):
        if event.get("transcript") is not None:
            self.reading.transcript = event["transcript"]

    def _error(self, event):
        err = event.get("error") or {}
        # The type, code and parameter only: the message could quote what
        # was sent.
        raise RealtimeResponseFailed(
            f"error event: type={err.get('type')} code={err.get('code')} "
            f"param={err.get('param')}")

    def _done(self, event):
        response = event.get("response") or {}
        reading = self.reading
        reading.usage = response.get("usage")
        reading.status = response.get("status")
        reading.total_s = self._conn._clock() - self.started
        reading.pcm = bytes(self.pcm)
        if self._mark is not None and self.pcm:
            self._mark("tts_last_byte")
        self.done = True
        if reading.status == "completed":
            return
        reason = (response.get("status_details") or {}).get("reason")
        if reading.status == "incomplete" and reason == "max_output_tokens":
            raise ReadingRejected("duration", "the token cap ended the response")
        raise RealtimeResponseFailed(
            f"response {reading.status}" + (f" ({reason})" if reason else ""))


# ── A checked reading, made again when it left the text ────────────────

class RealtimeSpeaker:
    """Reads one part at a time on one connection, checks each reading,
    and makes a part again when it failed: at most *attempts* tries per
    part, whatever failed (a check, an error, a timeout).

    *on_attempt(reading, accepted)* is called for every reading the
    model made, the rejected and the failed ones included, so each is
    recorded as paid; *on_check(clip_seconds)* for each edge check's
    transcriptions. Both are called from this thread."""

    def __init__(self, api_key, model, voice, settings, timeouts=None,
                 attempts=3, transcribe=None, on_attempt=None,
                 on_check=None, connect=None, clock=time.monotonic,
                 report=None):
        self.settings = settings
        self._timeouts = timeouts or Timeouts()
        self._attempts = attempts
        self._connection = RealtimeConnection(
            api_key, model, voice, self._timeouts, connect=connect,
            clock=clock)
        self._edge = (EdgeCheck(transcribe, settings)
                      if settings.edge and transcribe is not None else None)
        self._on_attempt = on_attempt or (lambda reading, accepted: None)
        self._on_check = on_check or (lambda seconds: None)
        self._report = report or (lambda message: None)
        # The readings of the last speak() call, rejected ones included.
        self.readings = []

    @property
    def stop(self):
        return self._connection.stop

    @stop.setter
    def stop(self, stopped):
        self._connection.stop = stopped

    def open(self):
        """Connect before the first part is there to read (a live call)."""
        self._connection.open()

    def speak(self, sent, mark=None):
        """A Reading of *sent* that passed every check; raises
        RealtimeSpeechFailed when every attempt failed, and
        RealtimeStopped as soon as ``stop`` says so."""
        expected = expected_seconds(sent, self.settings)
        _, longest = duration_bounds(sent, self.settings)
        tokens = max_output_tokens(sent, self.settings)
        self.readings = []
        last = None
        for attempt in range(1, self._attempts + 1):
            edge = self._edge.begin(sent, expected) if self._edge else None
            try:
                self._connection.open()
                reading = self._connection.read(
                    sent, tokens, longest,
                    on_audio=edge.feed if edge else None, mark=mark)
            except RealtimeStopped as e:
                self._bill(e.reading, False, edge)
                raise
            except RealtimeSpeechError as e:
                self._bill(e.reading, False, edge)
                last = e
                self._failed(attempt, sent, e)
                continue
            failed = self._check(sent, reading, edge)
            self._bill(reading, failed is None, edge)
            if failed is None:
                # Billed as made; kept without the quiet at its end.
                before = len(reading.pcm)
                reading.pcm = trim_quiet_tail(reading.pcm)
                reading.trimmed_s = (before - len(reading.pcm)) / PCM_BYTES_PER_SEC
                return reading
            last = ReadingRejected(failed.check, failed.describe())
            last.reading = reading
            self._failed(attempt, sent, last)
        raise RealtimeSpeechFailed(
            f"speech failed after {self._attempts} attempts; "
            f"last: {last}") from last

    def _bill(self, reading, accepted, edge):
        """Every reading the model made is paid, kept or not; so is each
        clip the edge check sent, also one sent before the reading
        failed."""
        if reading is not None and (reading.pcm or reading.usage):
            self.readings.append(reading)
            self._on_attempt(reading, accepted)
        if edge is not None and edge.clip_seconds:
            if reading is not None:
                reading.check_clip_seconds = list(edge.clip_seconds)
            self._on_check(list(edge.clip_seconds))

    def _check(self, sent, reading, edge):
        """The first failed CheckResult, or None. The free checks go
        first; the edge check, which is paid, only when they passed."""
        free = (lambda: transcript_check(sent, reading.transcript,
                                         self.settings),
                lambda: duration_check(sent, reading.seconds, self.settings),
                lambda: silence_check(reading.pcm, self.settings))
        for run in free:
            result = run()
            reading.checks.append(result)
            if not result.passed:
                return result
        if edge is None:
            return None
        result = edge.finish(reading.pcm)
        reading.checks.append(result)
        return None if result.passed else result

    def _failed(self, attempt, sent, error):
        reading = error.reading
        logger.warning(
            "Realtime speech attempt %s of %s failed (%s chars, %.1f s of "
            "audio): %s", attempt, self._attempts, len(sent),
            reading.seconds if reading is not None else 0.0, error)
        if isinstance(error, ReadingRejected):
            self._report(f"Speech reading rejected: {error.check}")

    def close(self):
        self._connection.close()
        if self._edge is not None:
            self._edge.close()
