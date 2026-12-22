"""The text rules of a live call (docs/LIVE-CALL.md): pure functions, no
database, no Redis.

- ``ListeningGate``: a reply that is only ``[listening]`` means "they are
  not finished". It is recognised from the first characters of the
  stream, before anything is shown or spoken.
- ``with_heard_line``: what the model is told of an interrupted reply on
  every later turn.
- ``silence_line`` and the call's note.
- ``joined_words``: an entry's words and a later transcript of it.
"""
import bisect
import difflib
import functools
import os
import re

from backend.utils.timefmt import _LEADING_STAMPS_RE
from backend.utils.tts_stream_text import _is_stamp_prefix

LISTENING = "[listening]"

# What the model reads at the place where the person began to speak over a
# reply. The second sentence only where something follows.
HEARD_LINE = ("[They began to speak here. They did not hear what follows.]")
HEARD_LINE_AT_END = "[They began to speak here.]"

# The turn asked for after a silence (POST /turn with "silent"): the call's
# note tells the model to answer then, even if the words are unfinished.
SILENCE_LINE = ("[They have been silent for a while now. Answer them, even "
                "if their words sound unfinished.]")

_NOTE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                          "prompts", "live_call_note.txt")


@functools.lru_cache(maxsize=1)
def call_note():
    """The call's note for the model (prompts/live_call_note.txt), in
    brackets as the mode notes are; the same bytes on every turn."""
    with open(_NOTE_PATH, encoding="utf-8") as f:
        return f"[Mode: Live call. {f.read().strip()}]"


# INTRODUCED CONSTANTS (heuristics of joined_words). Two texts are the
# same speech when at least half of the shorter one's words are found in
# the other in runs of three or more (single words agree by chance). Then
# a run of three words that only the earlier text has was said and not
# heard this time.
SAME_SPEECH_SHARE = 0.5
SAME_SPEECH_RUN = 3
LOST_RUN = 3
# Comparing two texts word by word takes time with the product of their
# lengths: at most this many words of each at once (2.5 minutes of
# speech), and at most ALIGN_PIECES such pieces of a longer text.
ALIGN_WORDS = 400
ALIGN_PIECES = 8
# A longer text is first cut into pieces at runs of this many words that
# each text has exactly once.
ANCHOR_RUN = 4


def joined_words(before, heard):
    """The words of an entry that already holds *before* and was then
    transcribed (or sent) as *heard*: nothing said before disappears, and
    everything is in the order it was said.

    Usually *heard* is the whole entry so far, *before* and what came
    after it: then it is the text, with the runs of words put back that
    only *before* has (a transcript can leave a sentence out). When it is
    other speech, or can't be compared in a short time, it follows
    *before*."""
    before, heard = (before or "").strip(), (heard or "").strip()
    if not before or not heard:
        return before or heard
    if " ".join(heard.split()).startswith(" ".join(before.split())):
        return heard
    old, new = (re.findall(r"\S+\s*", text) for text in (before, heard))
    keys = [[re.sub(r"\W+", "", word).casefold() for word in words]
            for words in (old, new)]
    if max(len(old), len(new)) <= ALIGN_WORDS:
        blocks = _same_words(*keys)
    else:
        blocks = _same_words_of_long_texts(*keys)
        if not blocks:
            # Nothing to hold on to: the end of the one may still be the
            # beginning of the other.
            tail, head = old[-ALIGN_WORDS:], new[:ALIGN_WORDS]
            middle = joined_words("".join(tail), "".join(head))
            return _put_together([old[:-ALIGN_WORDS], [middle],
                                  new[ALIGN_WORDS:]])
    shorter = min(len(old), len(new))
    run = min(SAME_SPEECH_RUN, shorter)
    if (sum(size for _, _, size in blocks if size >= run)
            < SAME_SPEECH_SHARE * shorter):
        return f"{before} {heard}"
    pieces, i, j = [], 0, 0
    for a, b, size in blocks + [(len(old), len(new), 0)]:
        # What is between two places where the texts agree.
        if (a - i) - (b - j) >= LOST_RUN:
            pieces.append(old[i:a])
        pieces.append(new[j:b + size])
        i, j = a + size, b + size
    return _put_together(pieces)


def _put_together(pieces):
    """Lists of words, each word with the space after it, as one text."""
    out = ""
    for piece in pieces:
        text = "".join(piece)
        if out and text and not out[-1].isspace():
            out += " "
        out += text
    return out.strip()


def _same_words(old, new):
    """[(place in old, place in new, how many)] of the words both have, in
    order."""
    return [tuple(block) for block in difflib.SequenceMatcher(
        None, old, new, autojunk=False).get_matching_blocks() if block.size]


def _once(words):
    """{run of ANCHOR_RUN words: its place}, for the runs that are there
    exactly once."""
    places = {}
    for i in range(len(words) - ANCHOR_RUN + 1):
        run = tuple(words[i:i + ANCHOR_RUN])
        places[run] = -1 if run in places else i
    return {run: i for run, i in places.items() if i >= 0}


def _same_words_of_long_texts(old, new):
    """The same as _same_words, for texts of any length: they are held
    together at runs of words that each has exactly once, and what is
    between two of those is compared word by word where it is short. []
    without such runs."""
    there = _once(new)
    pairs = sorted((i, there[run]) for run, i in _once(old).items()
                   if run in there)
    # The longest series of them that is in the same order in both.
    ends, last, before = [], [], {}
    for i, j in pairs:
        at = bisect.bisect_left(ends, j)
        before[i, j] = last[at - 1] if at else None
        if at == len(ends):
            ends.append(j)
            last.append((i, j))
        else:
            ends[at], last[at] = j, (i, j)
    series, pair = [], last[-1] if last else None
    while pair is not None:
        series.append(pair)
        pair = before[pair]
    if not series:
        return []
    blocks, i, j = [], 0, 0
    left = ALIGN_PIECES * ALIGN_WORDS * ALIGN_WORDS

    def add(a, b, size):
        if blocks and (blocks[-1][0] + blocks[-1][2],
                       blocks[-1][1] + blocks[-1][2]) == (a, b):
            a, b, before_it = blocks.pop()
            size += before_it
        blocks.append((a, b, size))
    for a, b in series[::-1] + [(len(old), len(new))]:
        cost = (a - i) * (b - j)
        if (cost and cost <= left
                and max(a - i, b - j) <= ALIGN_WORDS):
            left -= cost
            for x, y, size in _same_words(old[i:a], new[j:b]):
                add(i + x, j + y, size)
        if a < len(old) and b < len(new):
            add(a, b, 1)
        i, j = a + 1, b + 1
    return blocks


_LATER_MARKER_RE = re.compile(r"[ \t]*\[listening\]", re.IGNORECASE)
_MARKER_START_RE = re.compile(r"[ \t]*\[[a-z]*$", re.IGNORECASE)


def without_marker(text):
    """*text* without a ``[listening]`` written inside or after an answer:
    it is no word for the person."""
    return _LATER_MARKER_RE.sub("", text)


class ListeningGate:
    """Holds a reply's first characters back while they could still be the
    answer ``[listening]``.

    ``feed(text)`` returns the text to pass on ("" while it is held);
    ``listening`` turns True as soon as the marker is complete. Spaces and
    an echoed timestamp in front of it are ignored, its case too. What a
    model writes after the marker is dropped with it: the marker means
    that nothing is said. One further on in an answer is only left out.
    ``close()`` returns what is still held when the text ended without
    becoming the marker."""

    def __init__(self):
        self._held = ""
        self._open = True
        self.listening = False

    def feed(self, text):
        if self.listening:
            return ""
        self._held += text
        if not self._open:
            return self._later()
        start = _LEADING_STAMPS_RE.sub("", self._held).lstrip().lower()
        if start.startswith(LISTENING):
            self._open, self.listening = False, True
            self._held = ""
            return ""
        if not start or LISTENING.startswith(start) or (
                start.startswith("[") and _is_stamp_prefix(start)):
            return ""
        self._open = False
        return self._later()

    def _later(self):
        """The answer has begun: all of it but a marker, or what may yet
        become one."""
        text = without_marker(self._held)
        start = _MARKER_START_RE.search(text)
        if start and LISTENING.startswith(start.group(0).strip().lower()):
            self._held = text[start.start():]
            return text[:start.start()]
        self._held = ""
        return text

    def close(self):
        held, self._held = self._held, ""
        self._open = False
        return "" if self.listening else held


# The end of a sentence: its mark, closing quotes or brackets, then a
# space or the text's end; or an empty line.
_SENTENCE_END_RE = re.compile(
    r"[.!?…]+[\"'”’»)\]*_]*(?=\s|$)|\n\s*\n")


def nearest_sentence_end(text, at):
    """The place in *text* nearest to the character *at* where a sentence
    ends (or the text's start or end). Of two equally near ones the
    earlier. A pure function of its arguments, so the model reads the
    same bytes on every later turn."""
    end = len(text.rstrip())
    at = max(0, min(int(at), end))
    places = [0, end] + [m.end() if text[m.start()] != "\n" else m.start()
                         for m in _SENTENCE_END_RE.finditer(text)]
    return min((p for p in places if p <= end),
               key=lambda p: (abs(p - at), p))


def with_heard_line(content, heard):
    """*content*, an interrupted reply, with the line that says where the
    person began to speak, as the model reads it. Unchanged with *heard*
    None. Never stored, shown to the person or exported."""
    if heard is None or not content:
        return content
    place = nearest_sentence_end(content, heard)
    before, after = content[:place].rstrip(), content[place:].strip()
    if not after:
        return f"{before}\n{HEARD_LINE_AT_END}"
    lead = f"{before}\n" if before else ""
    return f"{lead}{HEARD_LINE}\n{after}"


def heard_value(text, heard, cut):
    """What to store as Node.heard_chars for a reply with *text* of which
    *heard* characters were heard when the person began to speak: None
    when they had heard it to its end and it was finished. *cut*: the
    reply was still being written and ends where it was stopped."""
    length = len(text.rstrip())
    heard = max(0, min(int(heard), length))
    if not cut and nearest_sentence_end(text, heard) >= length:
        return None
    return heard
