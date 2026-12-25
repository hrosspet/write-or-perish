"""Speech from ElevenLabs: text in, 24 kHz PCM out (TTS_ENGINE=elevenlabs,
A.237).

``Speaker.speak(text)`` makes one part: it sends the text
(``plain_text``), receives raw sound as a stream, checks it and gives it
the finish every part of Loore's speech has (``finish``): the loudness of
the Speech API engine's voice and the same short quiet at both ends. The
sound is encoded by ``Mp3Writer`` to the MP3 the Speech API sends (24
kHz, 128 kbit/s, 384-byte frames, no header), so nothing that plays or
joins parts sees a difference between the engines.

What differs from OpenAI's realtime model: ElevenLabs' models read, they
don't converse. In 16 readings with the default voice (English, Czech,
Slovak; three models) every word was heard by an independent
transcription, so there is no paid check of each part, only two free
ones: the length against what the text needs, and no long hole.

Privacy: a request carries the text, the model and the voice; no name,
number or address of a person. ``enable_logging=false`` asks not to keep
it (ElevenLabs documents it for Enterprise customers; others' requests
are accepted with it, and whether it is followed there is not
documented), and ``Speaker.forget()`` deletes the job's items from the
account's history. What could not be deleted at once is handed to
tasks/speech_history.py, which tries again later.

This module has no Flask, database or Celery code: tasks/tts.py's
ElevenLabsSpeechEngine gives it the settings and records the costs.
Nothing here logs or raises with the text in it: messages carry lengths,
codes and request ids.
"""
import logging
import math
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from backend.utils.realtime_speech import (
    CheckSettings, expected_seconds, quiet_profile)

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://api.elevenlabs.io"

# The models Loore can use, with the characters one request may have
# (elevenlabs.io/docs/overview/models and /pricing/api, 2026-12-23; for v4
# the two pages differ, the smaller figure is used; none is given for v4
# Turbo). A part of Loore's has at most 4,096.
MODELS = {
    "eleven_v4": 10_000,
    "eleven_v4_turbo": 10_000,
    "eleven_flash_v2_5": 40_000,
}

SAMPLE_RATE = 24000
PCM_BYTES_PER_SEC = SAMPLE_RATE * 2
OUTPUT_FORMAT = "pcm_24000"


# ── Errors ──────────────────────────────────────────────────────────────

class ElevenLabsError(Exception):
    """One request failed. *code* is ElevenLabs' own name for it (or this
    module's), *status* the HTTP status. *again*: sending it once more can
    help; *busy*: after waiting (too many at once, or the service is
    full)."""

    def __init__(self, code, status=None, again=False, busy=False,
                 request_id=None):
        super().__init__(
            f"{code}" + (f" (HTTP {status})" if status else "")
            + (f", request {request_id}" if request_id else ""))
        self.code = code
        self.status = status
        self.again = again
        self.busy = busy


class SpeechGivenUp(Exception):
    """A live call: the person began to speak, so the part is given up."""


class ElevenLabsSpeechFailed(Exception):
    """Every attempt at one part failed."""


def _error_of(status, body, request_id):
    """The error an answer other than 200 stands for. Only its code is
    kept: a message can quote the request."""
    code = None
    try:
        import json
        detail = json.loads(body).get("detail")
        if isinstance(detail, dict):
            # "code" is the documented name, "status" the older one.
            code = detail.get("code") or detail.get("status")
        elif isinstance(detail, list):
            code = "invalid_request"
    except (ValueError, AttributeError, TypeError):
        pass
    code = re.sub(r"[^A-Za-z0-9_.-]", "", str(code or ""))[:64] or "error"
    busy = status == 429
    return ElevenLabsError(code, status, again=busy or status >= 500,
                           busy=busy, request_id=request_id)


# ── The text as it is sent ──────────────────────────────────────────────

# Every pattern here is tried on lines a model or a person wrote, so none
# may repeat something that itself repeats: the time grows with the line,
# not with the ways to divide it (test_the_time_grows_with_the_text).
_RULE_MARKS = frozenset("-*_=")
_TABLE_RULE_CELL = re.compile(r"^:?-+:?$")
_QUOTE = re.compile(r"^(?:>\s?)+")
_HEADING = re.compile(r"^#{1,6}\s+")
_BULLET = re.compile(r"^[-*+•]\s+")
_NUMBERED = re.compile(r"^\d{1,3}[.)]\s+")
_CHECKBOX = re.compile(r"^\[[ xX]?\]\s+")
_ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")
# The group is a power ("2**10") and stays; every other mark goes.
_STARS = re.compile(
    r"((?<=\d)\*\*(?=\d))|\*{2,3}|(?<!\w)\*(?=\S)|(?<=\S)\*(?!\w)")
_LOW_LINES = re.compile(r"(?<!\w)_{1,3}(?=\S)|(?<=\S)_{1,3}(?!\w)")
_BREAK_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<(/?[A-Za-z][^<>\n]{0,200})>")
# Pictures that a reader has no word for: emoji, their joiners and
# variation marks. Arrows, degrees and currency signs stay.
_PICTURES = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B50\u2B55\uFE0E\uFE0F\u200D"
    "\u20E3\U000E0020-\U000E007F]")
_ENDS_WITH_PAUSE = ".!?:;,…"


def _with_pause(line):
    """A heading, a list item or a table row, ending with a full stop when
    it has no mark of its own: without one the reader runs into the next
    line."""
    bare = line.rstrip(" )]\"'”’»")
    return line if not bare or bare[-1] in _ENDS_WITH_PAUSE else line + "."


def _is_rule(line):
    """A line of nothing but three or more of the same mark, "---" or
    "* * *", or the line of dashes under a table's head."""
    marks = "".join(line.split())
    if len(marks) >= 3 and marks[0] in _RULE_MARKS and (
            marks.count(marks[0]) == len(marks)):
        return True
    if "|" not in line or "-" not in line:
        return False
    return all(_TABLE_RULE_CELL.match(cell.strip())
               for cell in line.strip().strip("|").split("|"))


def _without_brackets(line):
    """An aside in brackets, set off by commas instead: "the café (the one
    by the river) opens" is said as "the café, the one by the river,
    opens". The v4 models take a short aside in square or round brackets,
    ``[sighs]`` or ``(sighs)``, as a stage direction and don't say it
    (heard 2026-12-23). Brackets inside a word, "entry(s)", stay round."""
    line = line.replace("[", "(").replace("]", ")")
    if "(" not in line:
        return line
    # The next mark or letter after each place, for the closing ones.
    following, seen = [""] * len(line), ""
    for i in range(len(line) - 1, -1, -1):
        following[i] = seen
        if not line[i].isspace():
            seen = line[i]
    out, open_asides = [], 0

    def pause(mark, unless):
        """*mark* after what is written so far, when that does not end
        with one of *unless* or with nothing at all."""
        space = False
        while out and out[-1].isspace():
            space = bool(out.pop())
        if out and out[-1] not in unless:
            out.extend(mark)
        elif out and space:
            out.append(" ")

    for i, ch in enumerate(line):
        if ch == "(" and (i == 0 or not line[i - 1].isalnum()):
            open_asides += 1
            pause(", ", ".!?:;,…–—-\"“„(")
        elif ch == ")" and open_asides:
            open_asides -= 1
            if following[i] and following[i] not in ".!?:;,…)–—-":
                pause(",", ".!?:;,…")
        else:
            out.append(ch)
    return "".join(out)


def plain_text(text):
    """*text* (Markdown, links already spoken: utils/spoken_links) as a
    person would read it from the page: without the marks of its
    formatting (Flash makes noises of them) and without brackets, each
    heading, list item and table row ending in a pause. Empty when nothing
    is left to say (a line of pictures)."""
    out = []
    text = _BREAK_TAG.sub("\n", text or "")
    for line in text.split("\n"):
        line = _QUOTE.sub("", line.strip())
        if _is_rule(line):
            continue
        item = False
        for mark in (_HEADING, _BULLET):
            line, n = mark.subn("", line)
            item = item or bool(n)
        item = item or bool(_NUMBERED.match(line))
        line = _CHECKBOX.sub("", line)
        if line.startswith("|") or line.count("|") >= 2:
            cells = [c.strip() for c in line.strip("|").split("|")]
            line, item = ", ".join(c for c in cells if c), True
        line = _ESCAPED.sub(r"\1", line)
        line = _STARS.sub(lambda m: m.group(1) or "", line)
        line = _LOW_LINES.sub("", line)
        line = line.replace("~~", "").replace("`", "")
        line = _TAG.sub(r" \1 ", line)
        line = _without_brackets(line)
        line = _PICTURES.sub("", line)
        line = re.sub(r"\s{2,}", " ", line).strip()
        line = re.sub(r"\s+([.!?,;:])(?=\s|$)", r"\1", line)
        if item:
            line = _with_pause(line)
        out.append(line)
    said = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return said if re.search(r"[^\W_]", said) else ""


# ── The sound's finish ──────────────────────────────────────────────────
# INTRODUCED HEURISTICS (A.237), measured on 24 samples of ElevenLabs and
# 5 of the Speech API's voice alloy with the same texts, 2026-12-23.

# The loudness of the voiced places, in dB below full scale. The Speech
# API's voice: -18.3 (-19.9 LUFS); ElevenLabs' voices -17 to -22, a
# different one in every model. With -19 the default voice is at -20 LUFS.
LOUDNESS_DB = -19.0
# At most this much louder or quieter, so that a part of near-silence is
# not blown up.
MAX_GAIN_DB = 9.0
# No sample above this after the gain: loud places are turned down around
# themselves, not cut off.
CEILING = 10 ** (-1.0 / 20)
# The quiet kept before and after a part. ElevenLabs leaves 40-120 ms
# before and 170-330 ms after, so two parts follow each other after 0.3 s,
# while the same voice pauses 0.55-0.6 s between two sentences of one
# part. With these the pause between two parts is 0.5 s.
QUIET_BEFORE_SECS = 0.1
QUIET_AFTER_SECS = 0.4


def _levels(samples, window):
    """The highest absolute sample of each window."""
    import numpy as np
    n = len(samples) // window
    return np.abs(samples[:n * window]).reshape(n, window).max(axis=1)


def _voiced_db(samples):
    """The loudness of the places where somebody speaks: the RMS of the
    20 ms windows within 20 dB of the loud ones. None for silence."""
    import numpy as np
    w = SAMPLE_RATE // 50
    n = len(samples) // w
    if n == 0:
        return None
    rms = np.sqrt((samples[:n * w].reshape(n, w) ** 2).mean(axis=1))
    loud = float(np.percentile(rms, 95))
    if loud < 1e-3:
        return None
    voiced = rms[rms > loud * 0.1]
    return 20 * math.log10(float(np.sqrt((voiced ** 2).mean())))


def _limited(samples):
    """*samples* with every place above CEILING turned down: the gain of
    each 5 ms follows its own and its neighbours' peak and moves in a line
    from one to the next, so nothing is clipped."""
    import numpy as np
    w = SAMPLE_RATE // 200
    padded = np.concatenate([samples, np.zeros(-len(samples) % w)])
    peaks = np.abs(padded.reshape(-1, w)).max(axis=1)
    if not len(peaks) or peaks.max() <= CEILING:
        return samples
    gain = np.minimum(1.0, CEILING / np.maximum(peaks, 1e-9))
    around = np.minimum(np.minimum(gain, np.append(gain[1:], 1.0)),
                        np.append(1.0, gain[:-1]))
    centres = np.arange(len(around)) * w + w / 2
    curve = np.interp(np.arange(len(samples)), centres, around)
    return np.clip(samples * curve, -CEILING, CEILING)


def finish(pcm):
    """*pcm* at LOUDNESS_DB, with QUIET_BEFORE_SECS before the first sound
    and QUIET_AFTER_SECS after the last one: longer quiet is cut, missing
    quiet is added. Silence comes back as it is."""
    import numpy as np
    samples = np.frombuffer(
        bytes(pcm[:len(pcm) // 2 * 2]), dtype="<i2").astype(np.float64)
    samples = samples / 32768.0
    level = _voiced_db(samples)
    if level is None:
        return bytes(pcm)
    step = SAMPLE_RATE // 100
    levels = _levels(samples, step)
    floor = max(float(np.percentile(levels, 95)) * 0.05, 0.005)
    sounding = np.nonzero(levels > floor)[0]
    if not len(sounding):
        return bytes(pcm)
    before = int(QUIET_BEFORE_SECS * SAMPLE_RATE)
    after = int(QUIET_AFTER_SECS * SAMPLE_RATE)
    first = int(sounding[0]) * step
    last = (int(sounding[-1]) + 1) * step
    samples = np.concatenate([
        np.zeros(max(0, before - first)),
        samples[max(0, first - before):last + after],
        np.zeros(max(0, last + after - len(samples)))])
    gain = max(-MAX_GAIN_DB, min(MAX_GAIN_DB, LOUDNESS_DB - level))
    samples = _limited(samples * 10 ** (gain / 20))
    return (samples * 32767.0).round().astype("<i2").tobytes()


class Mp3Writer:
    """Writes one part to *path* as the MP3 the Speech API sends: 24 kHz
    mono, constant 128 kbit/s, frames only (no tag, no Xing header), so
    its size gives its length and players read it the same way.

    The encoder is started with this object, before the sound is there:
    starting it takes 0.2 to 0.6 s on a busy machine, encoding a sentence
    a few hundredths. Then write() once, or abort()."""

    def __init__(self, path, bitrate="128k"):
        self._path = Path(path)
        self._process = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar",
             str(SAMPLE_RATE), "-ac", "1", "-i", "pipe:0", "-b:a", bitrate,
             "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3",
             str(path)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)

    def write(self, pcm):
        try:
            self._process.communicate(input=pcm, timeout=120)
        except BaseException:
            self.abort()
            raise
        if self._process.returncode:
            self.abort()
            raise RuntimeError("ffmpeg could not write the MP3 (exit "
                               f"{self._process.returncode})")

    def abort(self):
        """Give it up: no process and no file stays."""
        if self._process.poll() is None:
            self._process.kill()
        self._process.wait()
        if self._process.stdin and not self._process.stdin.closed:
            self._process.stdin.close()
        self._path.unlink(missing_ok=True)


# ── One part ────────────────────────────────────────────────────────────

@dataclass
class Reading:
    """What one request delivered."""
    pcm: bytes = b""
    chars: int = 0
    # What ElevenLabs charged, from its header; None when it did not say.
    credits: float = None
    request_id: str = None
    history_item_id: str = None
    first_audio_s: float = None
    total_s: float = None

    @property
    def seconds(self):
        return len(self.pcm) / PCM_BYTES_PER_SEC


@dataclass
class Timeouts:
    """As the Speech API call's (tasks/tts.py): 5 s to connect, 30 s
    without data, after 30 s at least as fast as it plays, a cutoff for
    the whole answer."""
    connect: float = 5.0
    idle: float = 30.0
    slow_check: float = 30.0
    slow_min_realtime: float = 1.0
    cutoff: float = 290.0


# INTRODUCED HEURISTIC: how long a part waits when ElevenLabs is busy or
# too many requests run at once (the plan's limit: 2 on the free one, 3 to
# 15 on the paid ones), in seconds between the attempts: 15.5 s together.
BUSY_WAITS = (0.5, 1.0, 2.0, 4.0, 8.0)

# INTRODUCED HEURISTIC, the free checks. expected_seconds is measured on
# English; these models read letters only, so the bounds are wide: they
# catch an answer that broke off or runs on, not a slow voice. Scripts
# with a word in a sign or two (Chinese, Japanese) take 3 to 4 times the
# expected seconds.
MIN_FRACTION = 0.4
MAX_MULTIPLE = 5.0
FLOOR_SECS = 10.0
# The longest hole inside a part. Found in the samples: 0.9 s at most.
MAX_HOLE_SECS = 4.0


def length_bounds(text):
    expected = expected_seconds(text, CheckSettings())
    return expected * MIN_FRACTION, expected * MAX_MULTIPLE + FLOOR_SECS


def _check(text, pcm):
    """Raises ElevenLabsError (to be made again) for sound that can't be a
    whole reading of *text*."""
    seconds = len(pcm) / PCM_BYTES_PER_SEC
    shortest, longest = length_bounds(text)
    if not shortest <= seconds <= longest:
        raise ElevenLabsError(
            f"wrong_length: {seconds:.1f} s, expected {shortest:.1f} to "
            f"{longest:.1f}", again=True)
    longest_quiet, _inner, _tail = quiet_profile(pcm)
    if longest_quiet >= MAX_HOLE_SECS:
        raise ElevenLabsError(
            f"hole: {longest_quiet:.1f} s of quiet", again=True)


class MayNotDelete(Exception):
    """The key lacks the permission to delete from the history. *left*:
    the ids that stay there."""

    def __init__(self, status, left):
        super().__init__(f"HTTP {status}, {len(left)} item(s) left")
        self.status = status
        self.left = left


def delete_history(http, items, tries=2, wait=1.0, within=10.0,
                   clock=time.monotonic, sleep=time.sleep):
    """Delete *items* (history ids: text and sound of each) from the
    account's history. Returns the ids that are still there: a time-out, a
    busy or a broken service costs one item its turn, not the others
    theirs; what failed is tried again after *wait* seconds, *tries* times
    in all, and after *within* seconds the rest is left to the caller. An
    item that is not there (404) is done. Raises MayNotDelete when the key
    lacks the permission: no other item would go either."""
    started = clock()
    left = list(items)
    for turn in range(tries):
        if turn and left:
            sleep(wait)
        failed = []
        for n, item in enumerate(left):
            if clock() - started >= within:
                return failed + left[n:]
            try:
                status = http.delete(
                    f"/v1/history/{item}", timeout=5.0).status_code
            except httpx.HTTPError:
                status = None
            if status in (401, 403):
                raise MayNotDelete(status, failed + left[n:])
            if status not in (200, 404):
                failed.append(item)
        left = failed
        if not left:
            break
    return left


def history_client(api_key, base_url=DEFAULT_URL, transport=None):
    """A connection for delete_history outside a speech job."""
    return httpx.Client(base_url=base_url, headers={"xi-api-key": api_key},
                        timeout=5.0, transport=transport)


class Speaker:
    """The parts of one speech job over one HTTPS connection.

    *on_request(reading, accepted)* is called for every request that was
    answered with sound, also for one that is thrown away: it is paid.
    *on_item(id)* is called as soon as ElevenLabs names what it keeps of a
    request, before its sound is received: a job that is stopped there
    never reaches forget().
    *stop*, when set (a live call), is asked while a part is received;
    True gives the part up (SpeechGivenUp).
    *before_request*, when set, is called right before every request, also
    before one that is sent again; it raises when the text may not be sent
    any more, and what it raises goes to the caller."""

    stop = None
    before_request = None

    def __init__(self, api_key, model, voice, base_url=DEFAULT_URL,
                 keep_nothing=True, attempts=3, timeouts=None,
                 on_request=None, on_item=None, transport=None,
                 clock=time.monotonic, sleep=time.sleep):
        # Loaded now, not between the sound's arrival and its finish.
        import numpy  # noqa: F401
        self.model = model
        self.voice = voice
        self._keep_nothing = keep_nothing
        self._attempts = attempts
        self._timeouts = timeouts or Timeouts()
        self._on_request = on_request or (lambda reading, accepted: None)
        self._on_item = on_item or (lambda item: None)
        self._clock = clock
        self._sleep = sleep
        self._history = []
        self._http = httpx.Client(
            base_url=base_url, headers={"xi-api-key": api_key},
            timeout=httpx.Timeout(self._timeouts.idle,
                                  connect=self._timeouts.connect),
            # A call's next part can be a while away.
            limits=httpx.Limits(keepalive_expiry=60.0),
            transport=transport)

    # ── the connection ──────────────────────────────────────────────────
    def open(self):
        """Connect ahead (a live call): a question that costs nothing
        opens the connection the first part then uses. A key that may
        only speak is refused, over a connection that is open."""
        self._http.get(f"/v1/voices/{self.voice}", timeout=5.0)

    def close(self):
        self._http.close()

    def forget(self):
        """Delete what this job left in the account's history (text and
        sound). Returns the ids that are still there, for another try
        later (tasks/speech_history.py); raises MayNotDelete when the key
        lacks the permission."""
        items, self._history = self._history, []
        return delete_history(self._http, items, clock=self._clock,
                              sleep=self._sleep)

    # ── speaking ────────────────────────────────────────────────────────
    def speak(self, text, mark=None):
        """The reading of *text* as finished PCM. Raises
        ElevenLabsSpeechFailed when no attempt gave one, SpeechGivenUp
        when *stop* said so."""
        text = plain_text(text)
        if not text:
            # Nothing a voice could say (a line of pictures).
            return Reading(pcm=b"\0" * (int(
                SAMPLE_RATE * (QUIET_BEFORE_SECS + QUIET_AFTER_SECS)) * 2))
        attempt = waited = 0
        while True:
            try:
                return self._attempt(text, mark)
            except ElevenLabsError as e:
                if e.busy and waited < len(BUSY_WAITS):
                    self._wait(BUSY_WAITS[waited])
                    waited += 1
                    continue
                attempt += 1
                if not e.again or attempt >= self._attempts:
                    raise ElevenLabsSpeechFailed(
                        f"ElevenLabs speech failed after {attempt + waited} "
                        f"attempt(s), {len(text)} characters; last: {e}"
                    ) from e
                logger.warning("ElevenLabs speech failed, sending it again "
                               "(attempt %s of %s, %s characters): %s",
                               attempt, self._attempts, len(text), e)

    def _wait(self, seconds):
        until = self._clock() + seconds
        while True:
            self._look_for_a_stop()
            left = until - self._clock()
            if left <= 0:
                return
            self._sleep(min(left, 0.25))

    def _look_for_a_stop(self):
        if self.stop is not None and self.stop():
            raise SpeechGivenUp()

    def _attempt(self, text, mark):
        reading = Reading(chars=len(text))
        accepted = False
        try:
            self._receive(text, reading, mark)
            pcm = finish(reading.pcm)
            _check(text, pcm)
            reading.pcm = pcm
            accepted = True
            return reading
        finally:
            if reading.pcm or reading.credits:
                self._on_request(reading, accepted)

    def _receive(self, text, reading, mark):
        started = self._clock()
        received = bytearray()
        t = self._timeouts
        params = {"output_format": OUTPUT_FORMAT}
        if self._keep_nothing:
            params["enable_logging"] = "false"
        longest = length_bounds(text)[1]
        self._look_for_a_stop()
        if self.before_request is not None:
            self.before_request()
        try:
            with self._http.stream(
                    "POST", f"/v1/text-to-speech/{self.voice}/stream",
                    params=params,
                    json={"text": text, "model_id": self.model}) as resp:
                headers = resp.headers
                reading.request_id = headers.get("request-id")
                if resp.status_code != 200:
                    raise _error_of(resp.status_code, resp.read(),
                                    reading.request_id)
                try:
                    reading.credits = float(headers["character-cost"])
                except (KeyError, ValueError):
                    pass
                reading.history_item_id = headers.get("history-item-id")
                if reading.history_item_id:
                    self._history.append(reading.history_item_id)
                    self._on_item(reading.history_item_id)
                kind = headers.get("content-type", "")
                if "json" in kind or "text" in kind:
                    raise ElevenLabsError("no_audio", 200, again=True,
                                          request_id=reading.request_id)
                for data in resp.iter_bytes():
                    if not received and data:
                        reading.first_audio_s = self._clock() - started
                        if mark is not None:
                            mark("tts_first_byte")
                    received += data
                    reading.pcm = received
                    self._look_for_a_stop()
                    elapsed = self._clock() - started
                    if elapsed >= t.cutoff or (
                            elapsed >= t.slow_check
                            and reading.seconds
                            < elapsed * t.slow_min_realtime):
                        raise ElevenLabsError(
                            f"slow: {reading.seconds:.1f} s of audio in "
                            f"{elapsed:.0f} s", again=True,
                            request_id=reading.request_id)
                    if reading.seconds > longest:
                        raise ElevenLabsError(
                            f"wrong_length: more than {longest:.1f} s",
                            again=True, request_id=reading.request_id)
        except httpx.HTTPError as e:
            raise ElevenLabsError(type(e).__name__, again=True,
                                  request_id=reading.request_id) from e
        reading.total_s = self._clock() - started
        if not received:
            raise ElevenLabsError("no_audio", 200, again=True,
                                  request_id=reading.request_id)
        reading.pcm = bytes(received)
        if mark is not None:
            mark("tts_last_byte")
