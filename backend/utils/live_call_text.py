"""The text rules of a live call (docs/LIVE-CALL.md): pure functions, no
database, no Redis.

- ``ListeningGate``: a reply that is only ``[listening]`` means "they are
  not finished", one that is only ``[silent until stop]`` "they asked me to
  only listen", and ``[at stop]`` in front of an answer "I said that I
  prepare a change when they press Stop". They are recognised from the
  first characters of the stream, before anything is shown or spoken.
- ``with_heard_line``: what the model is told of an interrupted reply on
  every later turn.
- ``silence_line`` and the call's note.
- ``joined_words``: an entry's words and a later transcript of it;
  ``new_words``: only what a later one has in addition.
"""
import bisect
import difflib
import functools
import os
import re

from backend.utils.language_marks import raw_place, visible
from backend.utils.markdown_cut import cut_place, words_after
from backend.utils.timefmt import _LEADING_STAMPS_RE
from backend.utils.tts_stream_text import _is_stamp_prefix

LISTENING = "[listening]"
UNTIL_STOP = "[silent until stop]"
AT_STOP = "[at stop]"
MARKERS = (LISTENING, UNTIL_STOP, AT_STOP)

# What the model reads at the place where the person began to speak over a
# reply. The second sentence only where something follows.
HEARD_LINE = ("[They began to speak here. They did not hear what follows.]")
HEARD_LINE_AT_END = "[They began to speak here.]"
# The same when nobody spoke: Stop was pressed, the page was left, or live
# gave way to the recording (utils/interrupted.STOPPED_MARKER).
STOPPED_LINE = ("[You were stopped here. They did not hear what follows.]")
STOPPED_LINE_AT_END = "[You were stopped here.]"

# The turn asked for after a silence (POST /turn with "silent"): the call's
# note tells the model to answer then, even if the words are unfinished.
SILENCE_LINE = ("[They have been silent for a while now. Answer them, even "
                "if their words sound unfinished.]")

# The reply after Stop, when an answer before it said that Loore prepares a
# change then (AT_STOP). In the turn's notes, never stored.
PROMISED_LINE = (
    "[They have pressed Stop. The live conversation is over, and you have "
    "all your tools again. In it you told them that you would prepare a "
    "change when they press Stop: prepare it now, unless they have taken it "
    "back since, and say briefly what you prepared.]")

# In place of the closing words, when there is nothing to say (end_note).
# Never shown, never spoken.
NOTHING_TO_ADD = "[nothing to add]"
_NOTHING_RE = re.compile(r"[ \t]*\[\s*nothing to add\s*\]\.?",
                         re.IGNORECASE)

_PROMPTS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "prompts")


def _prompt(name):
    with open(os.path.join(_PROMPTS, name), encoding="utf-8") as f:
        return f.read().strip()


@functools.lru_cache(maxsize=2)
def call_note(tools=True):
    """The call's note for the model (prompts/live_call_note.txt), in
    brackets as the mode notes are; the same bytes on every turn. *tools*:
    the thread's prompt has any; without them (the first reflection) nothing
    is said about looking up and changing, which that prompt settles."""
    changes = f"\n{_prompt('live_call_changes.txt')}\n" if tools else ""
    note = _prompt("live_call_note.txt").replace("{changes}", changes)
    return f"[Mode: Live conversation. {note}]"


@functools.lru_cache(maxsize=4)
def end_note(tools=True, silent=True):
    """The note of the closing turn after Stop (prompts/live_call_end.txt,
    utils/live_call_closing). *tools*: the thread's prompt has any; without
    them (the first reflection) nothing is said about them, nor about notes
    and proposals. *silent*: the model may have nothing to say; not where its
    last reply has to tell the person something (free_period
    .LIMIT_NOTE_LAST)."""
    over, words, nothing, housekeeping = _prompt(
        "live_call_end.txt").split("\n\n")
    if not tools:
        over = over.replace(" You have all your tools again.", "")
        words = words.replace(", before you use any tool", "").replace(
            " If you promised them a change, say in a few words that they "
            "will find it below.", "")
    kept = [over, words] + ([nothing] if silent else []) + (
        [housekeeping] if tools else [])
    return "[" + "\n\n".join(kept) + "]"


def says_nothing(text):
    """Whether *text*, of a closing turn, begins with NOTHING_TO_ADD (its
    brackets may be missing when it is all there is, or the end of it when
    the provider failed)."""
    said = _LEADING_STAMPS_RE.sub("", text or "").strip()
    return (said.casefold().startswith(NOTHING_TO_ADD)
            or bool(said) and NOTHING_TO_ADD.startswith(said.casefold())
            or said.strip("[]. ").casefold() == NOTHING_TO_ADD.strip("[]"))


def _mark_begins(text):
    """Where the end of *text* may be the beginning of a mark: the place of
    its bracket, else the length of *text*."""
    at = text.rfind("[")
    tail = re.sub(r"\s+", " ", text[at + 1:]).strip().casefold()
    if at >= 0 and any(mark[1:].startswith(tail)
                       for mark in (NOTHING_TO_ADD, *MARKERS)):
        return at
    return len(text)


def closing_text(text):
    """The text of a closing turn without NOTHING_TO_ADD, or any other mark
    of a live conversation, wherever it stands; "" when it is only that."""
    said = _NOTHING_RE.sub("", without_marker(text or "")).strip()
    return "" if says_nothing(said) else said[:_mark_begins(said)].rstrip()


# INTRODUCED CONSTANTS (heuristics of joined_words). Two texts are the
# same speech when at least half of the shorter one's words are found in
# the other in runs of three or more (single words agree by chance).
SAME_SPEECH_SHARE = 0.5
SAME_SPEECH_RUN = 3
# Words that only the earlier text has were heard again, a little
# differently, when this share of their letters is in words that sound the
# same at that place (AGAIN_SHARE; two words of four letters or more sound
# the same from ALIKE_RATIO on), or when they are a word or two between
# places where both texts agree. Else they stay: a word that is there
# twice is better than one that is gone.
AGAIN_SHARE = 0.6
ALIKE_RATIO = 0.7
MISHEARD_WORDS = 2
# The beginning or the end of a sentence is looked for so many words away.
SENTENCE_WORDS = 15
# Without a run of three, only a text of so few words is looked for at the
# start of the later one.
SHORT_TEXT_WORDS = 12
# Comparing two texts word by word takes time with the product of their
# lengths: at most this many words of each at once (2.5 minutes of
# speech), and at most ALIGN_PIECES such pieces of a longer text. Words
# are compared by their sound at most SOUND_PAIRS times.
ALIGN_WORDS = 400
ALIGN_PIECES = 4
SOUND_PAIRS = 20_000
# A longer text is first cut into pieces at runs of this many words that
# each text has exactly once.
ANCHOR_RUN = 4


def joined_words(before, heard):
    """The words of an entry that already holds *before* and was then
    transcribed (or sent) as *heard*: nothing said before disappears, and
    everything is in the order it was said.

    Usually *heard* is the whole entry so far, *before* and what came
    after it: then it is the text, with the words put back that only
    *before* has (a transcript can leave a sentence out). When it is other
    speech, or can't be compared in a short time, it follows *before*."""
    before, heard = (before or "").strip(), (heard or "").strip()
    if not before or not heard:
        return before or heard
    if _plain(heard).startswith(_plain(before)):
        return heard
    two = _Two(before, heard)
    if two.too_long:
        # The end of the one may still be the beginning of the other.
        middle = joined_words("".join(two.old[-ALIGN_WORDS:]),
                              "".join(two.new[:ALIGN_WORDS]))
        return _put_together([two.old[:-ALIGN_WORDS], [middle],
                              two.new[ALIGN_WORDS:]])
    if not two.same_speech:
        return f"{before} {heard}"
    return _put_together(two.joined())


def new_words(before, heard):
    """What of *heard* was said after *before*: the whole entry so far
    without its first part (for an entry whose text the person has edited
    since). Everything when the two are not the same speech."""
    before, heard = (before or "").strip(), (heard or "").strip()
    if not before or not heard:
        return heard
    two = _Two(before, heard)
    if _plain(heard).startswith(_plain(before)):
        return "".join(two.new[len(two.old):]).strip()
    if two.too_long:
        return _put_together([
            [new_words("".join(two.old[-ALIGN_WORDS:]),
                       "".join(two.new[:ALIGN_WORDS]))],
            two.new[ALIGN_WORDS:]])
    if not two.same_speech:
        return heard
    return "".join(two.new[two.after_old():]).strip()


def _plain(text):
    return " ".join(text.split())


def _put_together(pieces):
    """Lists of words, each word with the space after it, as one text."""
    out = ""
    for piece in pieces:
        text = "".join(piece)
        if out and text and not out[-1].isspace():
            out += " "
        out += text
    return out.strip()


def _ends_sentence(word):
    return re.search(r"[.!?…][\"'”’»)]*$", word.strip()) is not None


def _place(parts, side, at, known):
    """(place in the earlier text, place in the later one) for the word
    *at* of the earlier (*side* 1) or the later one (3): inside words that
    both have, else a border of its part. *known*: when it is there."""
    if at == known[side // 2]:
        return known
    # The part that holds the word; for the earlier text, the one that
    # ends there.
    n = (bisect.bisect_left(parts, at, key=lambda part: part[2])
         if side == 1 else
         bisect.bisect_right(parts, at, key=lambda part: part[4]))
    kind, i, a, j, b = parts[min(n, len(parts) - 1)]
    if kind == "same":
        more = at - (i if side == 1 else j)
        return i + more, j + more
    return (a, b) if side == 1 else (i, j)


class _Two:
    """An earlier and a later text of one entry, compared word by word."""

    def __init__(self, before, heard):
        self.old, self.new = (re.findall(r"\S+\s*", text)
                              for text in (before, heard))
        self._o, self._n = (
            [re.sub(r"\W+", "", word).casefold() for word in words]
            for words in (self.old, self.new))
        # The last word was cut off in the middle: "riv" of "river".
        self._cut_off = self.old[-1].strip()[-1:].isalnum()
        self._pairs = SOUND_PAIRS
        short = max(len(self.old), len(self.new)) <= ALIGN_WORDS
        self._blocks = (_same_words if short else
                        _same_words_of_long_texts)(self._o, self._n)
        self.too_long = not short and not self._blocks
        self._solid = self._find_solid()
        self.same_speech = bool(self._solid) or (
            len(self.old) <= SHORT_TEXT_WORDS
            and self._again(0, len(self.old), 0, len(self.new), True)
            is not None)

    def _find_solid(self):
        """The runs in which the two agree; [] when they are not the same
        speech."""
        solid = [b for b in self._blocks if b[2] >= SAME_SPEECH_RUN]
        agree = sum(size for _, _, size in solid)
        if solid and solid[0][:2] == (0, 0):
            return solid        # the recording from its beginning again
        if not solid or agree < SAME_SPEECH_SHARE * min(
                len(self.old), len(self.new)):
            return []
        a, b, size = solid[-1]
        i, j = a + size, b + size
        if (agree < SAME_SPEECH_SHARE * len(self.old)
                and i < len(self.old) and j < len(self.new)
                and self._again(i, len(self.old), j, len(self.new), True)
                is None):
            # A few words of new speech were said before, too.
            return []
        return solid

    def joined(self):
        """The later text with what only the earlier one has, as pieces.
        Where the two say something different at one place, both stay, each
        as a whole sentence: the words they share there are said twice."""
        parts, i, j = [], 0, 0
        for a, b, size in self._solid + [(len(self.old), len(self.new), 0)]:
            parts += self._between(i, a, j, b, not size)
            parts.append(("same", a, a + size, b, b + size))
            i, j = a + size, b + size
        apart = []
        for kind, i, a, j, b in parts:
            if kind != "both":
                continue
            for _ in range(3):  # the border of a part may be inside one
                i, j = _place(parts, 3, j - self._sentence_before(j), (i, j))
            a, b = _place(parts, 1, a + self._sentence_after(a), (a, b))
            if apart and (i < apart[-1][1] or j < apart[-1][3]):
                before = apart.pop()
                i, j = min(i, before[0]), min(j, before[2])
                a, b = max(a, before[1]), max(b, before[3])
            apart.append((i, a, j, b))
        pieces, n, x, y = [], 0, 0, 0
        for i, a, j, b in apart + [(len(self.old),) * 2
                                   + (len(self.new),) * 2]:
            # Up to there from the parts, of which only one text is used.
            while n < len(parts):
                kind, _, old_end, _, new_end = parts[n]
                if kind == "old":
                    pieces.append(self.old[x:min(old_end, i)])
                else:
                    pieces.append(self.new[y:min(new_end, j)])
                if old_end > i or new_end > j:
                    break
                x, y, n = max(x, old_end), max(y, new_end), n + 1
            pieces += [self.old[i:a], self.new[j:b]]
            x, y = a, b
        return pieces

    def after_old(self):
        """The place in the later text where the earlier one has ended."""
        a, b, size = self._solid[-1] if self._solid else (0, 0, 0)
        i, j = a + size, b + size
        if i == len(self.old) or j == len(self.new):
            return j
        end = self._again(i, len(self.old), j, len(self.new), True)
        if end is None:
            return j - min(self._sentence_before(j), size)
        return j + end

    def _sentence_before(self, j):
        """How many words of the later text's sentence stand before its
        word *j*; 0 when its beginning is not near."""
        for back in range(SENTENCE_WORDS + 1):
            if j - back == 0 or _ends_sentence(self.new[j - back - 1]):
                return back
        return 0

    def _sentence_after(self, a):
        """How many words the earlier text's sentence goes on for after
        its first *a* words; 0 when its end is not near."""
        for more in range(min(SENTENCE_WORDS, len(self.old) - a) + 1):
            if _ends_sentence(self.old[a + more - 1]):
                return more
        return 0

    def _between(self, i, a, j, b, tail):
        """What stands between two runs, old[i:a] and new[j:b], as (kind,
        i, a, j, b): "old" and "new" are only there, "same" in both,
        "again" was heard differently and "both" is something else in each.
        *tail*: after the last run, where the later text goes on."""
        inside = []
        if (self._misheard(i, a, j, b, tail)
                or i < a and j < b
                and self._again(i, a, j, b, tail) is not None):
            inside = [(p, q, size) for p, q, size in self._blocks
                      if i <= p and p + size <= a and j <= q
                      and q + size <= b]
        parts = []
        for p, q, size in inside + [(a, b, 0)]:
            end = tail and not size
            if i == p or j == q:
                kind = "new" if i == p else "old"
            elif (self._misheard(i, p, j, q, end)
                    or self._again(i, p, j, q, end) is not None):
                kind = "again"
            else:
                kind = "both"
            parts.append((kind, i, p, j, q))
            if size:
                parts.append(("same", p, p + size, q, q + size))
            i, j = p + size, q + size
        return parts

    @staticmethod
    def _misheard(i, a, j, b, tail):
        return (not tail and i < a and j < b and a - i <= MISHEARD_WORDS
                and b - j <= MISHEARD_WORDS + 1)

    def _again(self, i, a, j, b, tail):
        """Whether old[i:a] was heard again in new[j:b], a little
        differently: how many of the later words that takes, or None. With
        *tail* only the beginning of the later ones is looked at."""
        old, new = self._o[i:a], self._n[j:b]
        if tail:
            new = new[:2 * len(old) + 2]
        if len(old) * len(new) > self._pairs:
            return None
        self._pairs -= len(old) * len(new)
        # The most letters of the earlier words that are found again in
        # the same order, and after how many of the later words.
        best = [(0, 0)] * (len(new) + 1)
        for x, word in enumerate(old):
            row = [(0, 0)]
            for y, other in enumerate(new):
                here = max(best[y + 1], row[y], key=lambda v: (v[0], -v[1]))
                if self._alike(word, other, i + x == len(self._o) - 1):
                    letters = best[y][0] + len(word)
                    if letters > here[0]:
                        here = (letters, y + 1)
                row.append(here)
            best = row
        letters, end = best[-1]
        if letters < AGAIN_SHARE * sum(map(len, old)):
            return None
        return end

    def _alike(self, word, other, last):
        if word == other:
            return True
        if last and self._cut_off and word and other.startswith(word):
            return True
        if min(len(word), len(other)) < 4:
            return False
        match = difflib.SequenceMatcher(None, word, other, autojunk=False)
        return (match.real_quick_ratio() >= ALIKE_RATIO
                and match.quick_ratio() >= ALIKE_RATIO
                and match.ratio() >= ALIKE_RATIO)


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


_LATER_MARKER_RE = re.compile(
    r"[ \t]*(?:%s)" % "|".join(map(re.escape, MARKERS)), re.IGNORECASE)
_MARKER_START_RE = re.compile(r"[ \t]*\[[a-z ]*$", re.IGNORECASE)


def without_marker(text):
    """*text* without a mark (MARKERS) written inside or after an answer:
    it is no word for the person."""
    said = _LATER_MARKER_RE.sub("", text)
    # Behind a mark at the very start the answer begins with its first word.
    return said if text[:1].isspace() else said.lstrip()


class ListeningGate:
    """Holds a reply's first characters back while they could still be one
    of the MARKERS.

    ``feed(text)`` returns the text to pass on ("" while it is held).
    ``listening`` turns True as soon as the answer is known to be
    ``[listening]`` or ``[silent until stop]`` (then ``until_stop`` too):
    nothing is said, and what a model writes after the mark is dropped
    with it. ``promised`` turns True with ``[at stop]``, which is left out
    of the answer it stands in. Spaces and an echoed timestamp in front of
    a mark are ignored, its case too; one further on in an answer is only
    left out. ``close()`` returns what is still held when the text ended
    without becoming a mark."""

    def __init__(self):
        self._held = ""
        self._open = True
        self.listening = False
        self.until_stop = False
        self.promised = False

    def feed(self, text):
        if self.listening:
            return ""
        self._held += text
        if not self._open:
            return self._later()
        start = _LEADING_STAMPS_RE.sub("", self._held).lstrip().lower()
        for marker in (LISTENING, UNTIL_STOP):
            if start.startswith(marker):
                self._open, self.listening = False, True
                self.until_stop = marker == UNTIL_STOP
                self._held = ""
                return ""
        if start.startswith(AT_STOP):
            # The answer comes after it.
            self.promised = True
            stamped = _LEADING_STAMPS_RE.sub("", self._held).lstrip()
            self._held = stamped[len(AT_STOP):].lstrip()
            return self.feed("") if self._held else ""
        if not start or any(m.startswith(start) for m in MARKERS) or (
                start.startswith("[") and _is_stamp_prefix(start)):
            return ""
        self._open = False
        return self._later()

    def _later(self):
        """The answer has begun: all of it but a mark, or what may yet
        become one."""
        if AT_STOP in self._held.lower():
            self.promised = True
        text = without_marker(self._held)
        start = _MARKER_START_RE.search(text)
        begun = start.group(0).strip().lower() if start else ""
        if begun and any(m.startswith(begun) for m in MARKERS):
            self._held = text[start.start():]
            return text[:start.start()]
        self._held = ""
        return text

    def close(self):
        held, self._held = self._held, ""
        self._open = False
        return "" if self.listening else held


# A proposal in a reply begins with such a line (prompts/agentic.txt).
_PROPOSAL_LINE_RE = re.compile(r"^(?:###[ \t]|:::share)", re.MULTILINE)


class ClosingGate:
    """What of a closing turn is said aloud, and shown while it is written:
    its closing words. ``feed(text)`` returns the new part of them, ("",
    "") while nothing of it is known to be: (to show, to speak).

    A mark (NOTHING_TO_ADD, MARKERS) is left out wherever it stands, and what
    may become one is held back until it is known. When the text begins with
    NOTHING_TO_ADD, nothing of it is said. Nothing is spoken from the first
    line of a proposal on."""

    def __init__(self):
        self._text = ""
        self._shown = 0
        self._spoken = 0
        self.nothing = False

    def feed(self, text, over=False):
        if self.nothing:
            return "", ""
        self._text += text
        begun = _LEADING_STAMPS_RE.sub("", self._text).lstrip()
        start = begun.casefold()
        if (start.startswith(NOTHING_TO_ADD)
                or over and says_nothing(self._text)):
            self.nothing = True
            return "", ""
        known = _NOTHING_RE.sub("", without_marker(begun)).lstrip()
        if not over and not self._shown and (
                "nothing to add.".startswith(start.rstrip())
                or start.startswith("[") and _is_stamp_prefix(start)):
            return "", ""
        # Spaces wait too: with a mark behind them they are left out.
        known = known[:_mark_begins(known)].rstrip(" \t")
        shown, self._shown = known[self._shown:], max(self._shown, len(known))
        until = len(known)
        proposal = _PROPOSAL_LINE_RE.search(known)
        if proposal is not None:
            until = proposal.start()
        elif not over:
            # A last line that may become one.
            line = known.rfind("\n") + 1
            if known[line:line + 1] in ("#", ":"):
                until = line
        until = max(until, self._spoken)
        spoken, self._spoken = known[self._spoken:until], until
        return shown, spoken


def with_heard_line(content, heard, stopped=False):
    """*content*, an interrupted reply, with the line that says where the
    person began to speak, as the model reads it: at the place where the
    thread divides the reply for people (utils/interrupted), also in the
    middle of a sentence. The text is cut there as it is; emphasis or a link
    may stand open. *stopped*: nobody spoke, Stop was pressed or live ended
    otherwise. A pure function of its arguments, so the model reads the
    same bytes on every later turn. Unchanged with *heard* None. The line is
    never stored, shown to the person or exported.

    *content* has its language marks (Node.get_raw_content), and *heard*
    counts the text people see, without them."""
    if heard is None or not content:
        return content
    place = raw_place(content, cut_place(visible(content), heard))
    before, after = content[:place].rstrip(), content[place:].strip()
    if not after:
        line = STOPPED_LINE_AT_END if stopped else HEARD_LINE_AT_END
        return f"{before}\n{line}"
    lead = f"{before}\n" if before else ""
    return f"{lead}{STOPPED_LINE if stopped else HEARD_LINE}\n{after}"


def heard_value(text, heard, cut):
    """What to store as Node.heard_chars for a reply with *text* of which
    *heard* characters were heard when the person began to speak: None
    when it was finished and they had heard it to its end. *heard* is an
    estimate, so the last word of several may be missing. *cut*: the reply
    was still being written and ends where it was stopped."""
    length = len(text.rstrip())
    heard = max(0, min(int(heard), length))
    missing = words_after(text, heard)
    if not cut and (missing == 0
                    or missing == 1 and words_after(text, 0) > 1):
        return None
    return heard
