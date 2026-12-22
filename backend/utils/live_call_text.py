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


def joined_words(before, heard):
    """The words of an entry that already holds *before* and was then
    transcribed (or sent) as *heard*: nothing said before disappears, and
    everything is in the order it was said.

    Usually *heard* is the whole entry so far, *before* and what came
    after it: then it is the text, with the runs of words put back that
    only *before* has (a transcript can leave a sentence out). When it is
    other speech, it follows *before*."""
    before, heard = (before or "").strip(), (heard or "").strip()
    if not before or not heard:
        return before or heard
    old, new = (re.findall(r"\S+\s*", text) for text in (before, heard))
    keys = [[re.sub(r"\W+", "", word).casefold() for word in words]
            for words in (old, new)]
    match = difflib.SequenceMatcher(None, *keys, autojunk=False)
    shorter = min(len(old), len(new))
    run = min(SAME_SPEECH_RUN, shorter)
    same = sum(block.size for block in match.get_matching_blocks()
               if block.size >= run)
    if same < SAME_SPEECH_SHARE * shorter:
        return f"{before} {heard}"
    out = []
    for _, i1, i2, j1, j2 in match.get_opcodes():
        if (i2 - i1) - (j2 - j1) >= LOST_RUN:
            if out and not out[-1][-1].isspace():
                out[-1] += " "
            out.extend(old[i1:i2])
            if not out[-1][-1].isspace():
                out[-1] += " "
        out.extend(new[j1:j2])
    return "".join(out).strip()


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
