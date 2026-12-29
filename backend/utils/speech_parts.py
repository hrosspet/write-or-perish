"""What Loore does itself around a voice that only reads: the text made
plain before it is sent, and the finish of the sound that comes back
(A.238). No service, no key, no Flask, database or Celery code.

- ``plain_text``: Markdown as a person would read it from the page.
- ``finish``: the loudness of the Speech API engine's voice and the same
  short quiet at both ends of every part.
- ``Mp3Writer``: the MP3 the Speech API sends (24 kHz, 128 kbit/s,
  384-byte frames, no header), so nothing that plays or joins parts sees a
  difference between the engines.
- The bounds of the free checks, and what a request delivered
  (``Reading``).
"""
import logging
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
PCM_BYTES_PER_SEC = SAMPLE_RATE * 2


class SpeechGivenUp(Exception):
    """A live call: the person began to speak, so the part is given up."""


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
    opens". Some voices take a short aside in square or round brackets,
    ``[sighs]`` or ``(sighs)``, as a stage direction and don't say it.
    Brackets inside a word, "entry(s)", stay round."""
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
    formatting (some voices make noises of them) and without brackets, each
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
# INTRODUCED HEURISTICS (A.238), measured on 5 samples of the Speech API's
# voice alloy (2026-12-23) and one of each of 117 of Microsoft's voices
# (2026-12-29).

# The loudness of the voiced places, in dB below full scale. The Speech
# API's voice: -18.3 (-19.9 LUFS); Microsoft's voices -16 to -28. After
# the finish all of them are at -19.
LOUDNESS_DB = -19.0
# At most this much louder or quieter, so that a part of near-silence is
# not blown up.
MAX_GAIN_DB = 9.0
# No sample above this after the gain: loud places are turned down around
# themselves, not cut off.
CEILING = 10 ** (-1.0 / 20)
# The quiet kept before and after a part. Microsoft's voices leave 0.03 to
# 0.78 s before and 0.11 to 0.63 s after; the longest pause inside their
# sample is 0.5 (the default voice) to 2.0 s, 0.7 in the middle. With these
# the pause between two parts is 0.5 s.
QUIET_BEFORE_SECS = 0.1
QUIET_AFTER_SECS = 0.4


# INTRODUCED HEURISTIC: a part is worked on in pieces of this many seconds.
# As 64-bit numbers it is four times its size, and more than one such array
# is needed: a part of 266 s took up to 310 MB as a whole, 39 MB in pieces.
PIECE_SECS = 10


def _floats(samples):
    """*samples* with 1.0 as the loudest there is."""
    return samples / 32768.0 if samples.dtype.kind == "i" else samples


def _of_windows(samples, window, measure):
    """*measure* of each window: it gets a row of numbers per window, and
    returns one number per row."""
    import numpy as np
    n = len(samples) // window
    rows = max(1, PIECE_SECS * SAMPLE_RATE // window)
    return np.concatenate([np.zeros(0)] + [
        measure(_floats(samples[row * window:min(n, row + rows) * window])
                .reshape(-1, window))
        for row in range(0, n, rows)])


def _peaks(samples, window):
    """The highest absolute sample of each window."""
    import numpy as np
    return _of_windows(samples, window, lambda x: np.abs(x).max(axis=1))


def _voiced_db(samples):
    """The loudness of the places where somebody speaks: the RMS of the
    20 ms windows within 20 dB of the loud ones. None for silence."""
    import numpy as np
    rms = _of_windows(samples, SAMPLE_RATE // 50,
                      lambda x: np.sqrt((x ** 2).mean(axis=1)))
    if not len(rms):
        return None
    loud = float(np.percentile(rms, 95))
    if loud < 1e-3:
        return None
    voiced = rms[rms > loud * 0.1]
    return 20 * math.log10(float(np.sqrt((voiced ** 2).mean())))


def _louder(samples, factor):
    """*samples* times *factor*, with every place above CEILING turned
    down: the gain of each 5 ms follows its own and its neighbours' peak
    and moves in a line from one to the next, so nothing is clipped."""
    import numpy as np
    w = SAMPLE_RATE // 200
    peaks = _peaks(np.append(samples, np.zeros(-len(samples) % w, "<i2")),
                   w) * factor
    too_loud = len(peaks) and peaks.max() > CEILING
    if too_loud:
        gain = np.minimum(1.0, CEILING / np.maximum(peaks, 1e-9))
        around = np.minimum(np.minimum(gain, np.append(gain[1:], 1.0)),
                            np.append(1.0, gain[:-1]))
        centres = np.arange(len(around)) * w + w / 2
    out = np.empty(len(samples), "<i2")
    piece = PIECE_SECS * SAMPLE_RATE
    for start in range(0, len(samples), piece):
        x = _floats(samples[start:start + piece]) * factor
        if too_loud:
            places = np.arange(start, start + len(x))
            x = np.clip(x * np.interp(places, centres, around),
                        -CEILING, CEILING)
        out[start:start + piece] = (x * 32767.0).round()
    return out


def finish(pcm):
    """*pcm* at LOUDNESS_DB, with QUIET_BEFORE_SECS before the first sound
    and QUIET_AFTER_SECS after the last one: longer quiet is cut, missing
    quiet is added. Silence comes back as it is."""
    import numpy as np
    samples = np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 2)
    level = _voiced_db(samples)
    if level is None:
        return bytes(pcm)
    step = SAMPLE_RATE // 100
    levels = _peaks(samples, step)
    floor = max(float(np.percentile(levels, 95)) * 0.05, 0.005)
    sounding = np.nonzero(levels > floor)[0]
    if not len(sounding):
        return bytes(pcm)
    before = int(QUIET_BEFORE_SECS * SAMPLE_RATE)
    after = int(QUIET_AFTER_SECS * SAMPLE_RATE)
    first = int(sounding[0]) * step
    last = (int(sounding[-1]) + 1) * step
    samples = np.concatenate([
        np.zeros(max(0, before - first), "<i2"),
        samples[max(0, first - before):last + after],
        np.zeros(max(0, last + after - len(samples)), "<i2")])
    gain = max(-MAX_GAIN_DB, min(MAX_GAIN_DB, LOUDNESS_DB - level))
    return _louder(samples, 10 ** (gain / 20)).tobytes()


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
    request_id: str = None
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


# INTRODUCED HEURISTIC: how long a part waits when the service is busy or
# too many requests run at once, in seconds between the attempts: 15.5 s
# together.
BUSY_WAITS = (0.5, 1.0, 2.0, 4.0, 8.0)

# INTRODUCED HEURISTIC, the free checks: a reading shorter than this part
# of the expected length broke off. FLOOR_SECS: short texts are read slower,
# so the longest that is accepted is this much more.
MIN_FRACTION = 0.4
FLOOR_SECS = 10.0
# The longest hole inside a part. Found in the samples: 2.0 s at most.
MAX_HOLE_SECS = 4.0
