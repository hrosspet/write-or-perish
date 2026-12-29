"""The language of a passage, marked in an entry's own text (A.260).

Microsoft's voice has to be told which language each passage is in. Loore
finds it itself (utils/text_language.passages); whoever writes the text knows
it better, also for one foreign word. The model that writes a reply is asked
(NOTE) to write ``<lang cs>Někde u starého mostu</lang>``, and a person can
write the same in their own entries (Peter, 2026-12-29).

**The marks stay in the stored text, and nobody is shown one.**
``Node.get_content`` leaves them out (``visible``), so everything that shows,
searches, quotes, shares or sends an entry has the text without them.
``Node.get_raw_content`` is for the four places that need them: the edit
window (its own field, ``raw_content``), the model that reads the thread (in
the form of ``for_model``), the voice, and the person's own download.

**What counts as a mark** in a stored text: a complete pair with the code of a
known language and at most one script or region, ``<lang cs>…</lang>``,
``<lang pt-BR>…</lang>`` or ``<lang zh-Hant>…</lang>``, also one inside
another; not in code (a fenced block or backticks on one line). Anything else
is ordinary text and is shown: a mark that could hold words would tell the
model something that no reader sees.

**What a model writes** goes through ``MarkReader`` first, while it streams.
A model also forgets to close a mark or writes a wrong one (``<lang="cs">``,
``<lang>``): right ones are stored in the one way above, the others are taken
out, so that none of them becomes text a person sees.

**A change to the text without marks** (an answer cut at a sentence, a ticked
box, an edit in a phone app that knows no marks) keeps those of the passages
it didn't touch: ``carried``.

For the voice the passages go through the steps of reading aloud, which cut
the text and take out formatting, as signs no text has (Unicode
noncharacters) before each word: ``tagged``. ``read_tags`` turns them into
passages again right before the request, and azure_speech decides what the
voice is told. Words, not passages, carry them, so that a text may be cut
anywhere.
"""
import bisect
import functools
import itertools
import os
import re

# Appended to the notes of every reply that can be read aloud.
NOTE = (
    "If a passage of your reply is in another language than the rest, such "
    "as a quote, a title or a phrase, put it between <lang xx> and </lang>, "
    "where xx is that language's code, for example <lang cs>Někde u starého "
    "mostu</lang>. It tells the voice that reads you aloud how to pronounce "
    "it, and the passage is then read like a sentence of its own. So leave "
    "the marks out for names and for foreign words that people use in "
    "everyday speech, such as \"fresh start\" in a Czech sentence. Mark a "
    "single word only if it would be misunderstood otherwise. The marks are "
    "never shown or spoken, so don't mention them.")


def are_on(config):
    """Whether marks are asked for and told to the voice: Microsoft's only.
    They are taken out of what is shown whatever the voice."""
    return config.get("TTS_ENGINE") == "azure"


# ── Marks in a text ─────────────────────────────────────────────────────

# ISO 639-1, two old codes, and what else voices are named by.
_LANGUAGES = frozenset("""
    aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch
    co cr cs cu cv cy da de dv dz ee el en eo es et eu fa ff fi fj fo fr fy ga
    gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja
    jv ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv
    mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj om or
    os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr
    ss st su sv sw ta te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi
    vo wa wo xh yi yo za zh zu iw in fil yue wuu cmn grc""".split())

# Also wrong ones: <lang>, <lang="cs">, < /LANG>. One line, a few signs. Not
# one with a word behind the language, or behind the end's "lang": that is one
# without its ">", and the next ">" is another's.
_MARK = re.compile(r"<[ \t]?(/?)[ \t]?lang(?![A-Za-z])"
                   r"(?![ \t]*[^ \t<>\n`]+[ \t]+\w|(?<=/lang)[ \t]+\w)"
                   r"([^<>\n`]{0,60})>", re.IGNORECASE)
# The beginning of a mark whose rest may still come.
_BEGINNING = re.compile(
    r"<[ \t]?/?[ \t]?(?:l(?:a(?:n(?:g(?:[^A-Za-z<>\n`][^<>\n`]{0,59})?)?)?)?)?",
    re.IGNORECASE)
# One that never got its ">", up to the words behind it.
_ITS_LANGUAGE = (
    r"[ \t]*((?:[=:]?[ \t]*[\"']?(?:" + "|".join(sorted(_LANGUAGES))
    + r")(?:[-_][a-z0-9]{2,8})*(?!\w)[\"']?[ \t]*)?)")
_WITHOUT_ITS_END = re.compile(
    r"<[ \t]?/?[ \t]?lang(?![A-Za-z])" + _ITS_LANGUAGE, re.IGNORECASE)
# The same in the middle of a text, where it is certain that none comes: after
# more signs than a mark has, or at one that a mark doesn't have.
_UNFINISHED = (r"<(/?)lang(?![A-Za-z])"
               r"(?=[^<>\n`]{0,60}[<>\n`]|[^<>\n`]{61})" + _ITS_LANGUAGE)
# The only two forms that count in a stored text. Nothing in them but a code:
# nobody is shown them, and a model reads them.
_RIGHT = re.compile(
    r"</lang>|<lang +(?:" + "|".join(sorted(_LANGUAGES)) + r")(?:[-_](?:"
    r"hans|hant|latn|cyrl|arab|[a-z]{2}|[0-9]{3}))?>", re.IGNORECASE)
_CLOSING = re.compile("</lang>", re.IGNORECASE)
# "cs", "pt-BR"; of "es-419" and the like the language only.
_CODE = re.compile(
    r"(?<![A-Za-z])([A-Za-z]{2,3})(?:[-_]([A-Za-z0-9]{2,8}))*\W*$")
_SCRIPT = {"hant": "TW", "hans": "CN"}


@functools.lru_cache(maxsize=256)
def _code(attributes):
    """The language in what stands after "lang", or None: "cs", "pt-BR"."""
    match = _CODE.search(attributes)
    if match is None or match.group(1).lower() not in _LANGUAGES:
        return None
    language, region = match.group(1).lower(), match.group(2) or ""
    region = _SCRIPT.get(region.lower(), region).upper()
    if len(region) != 2 or not region.isalpha():
        return language
    return f"{language}-{region}"


# A line that begins a block of code, and what can still become one: with at
# most 200 signs of each kind, so that a growing line is decided soon.
_BEFORE_FENCE = r"[ \t>]{0,200}(?:(?:[-*+]|\d{1,9}[.)])[ \t]{1,200})?"
_FENCE = re.compile(_BEFORE_FENCE + r"(`{3,200}(?!`)|~{3,200}(?!~))")
_FENCE_BEGINS = re.compile(
    r"[ \t>]{0,200}(?:(?:[-*+]|\d{1,9}[.)]?)(?:[ \t]{1,200}|$))?"
    r"(?:`{0,200}|~{0,200})")
_FENCE_ENDS = re.compile(r"[ \t>]*(`{3,}|~{3,})[ \t]*")
_ANY_MARK = re.compile(f"{_MARK.pattern}|{_UNFINISHED}", re.IGNORECASE)
_MARK_OR_BACKTICKS = re.compile(_ANY_MARK.pattern + r"|(?<![\\`])`+",
                                re.IGNORECASE)
_ESCAPED = re.compile(r"(?:\\`*)?\Z")
_BACKTICKS = re.compile("`+")
_WORD = re.compile(r"\w*")
_LINE = re.compile(r"[^\n]*\n|[^\n]+")


class _Scanner:
    """Finds the marks of a text that arrives in pieces, but for those in
    code. ``feed`` and ``close`` return [(words, None) or (a mark as it is
    written, its match)]; joined, the first ones are the text. Held back is
    only what may still become a mark, and one after a backtick until its
    line shows whether that began code."""

    def __init__(self):
        self._line = ""         # from the first sign that isn't certain
        self._given = 0         # how much of it went out all the same
        self._begins = True     # whether it is the line's beginning
        self._fence = None      # the signs that opened a block of code
        # While the line begins with backticks that may begin code: how many
        # they are (0: that isn't certain yet), where the last ones begin if
        # more of them may come, and how far the line has been looked at.
        self._waits = False
        self._ticks, self._last_ticks, self._looked = 0, None, 0

    def feed(self, text):
        out = []
        for piece in _LINE.findall(text):
            self._line += piece
            out += self._next(whole=piece.endswith("\n"))
        return out

    def close(self):
        return self._next(whole=True)

    def _next(self, whole):
        parts, certain = self._read(whole)
        out = []
        for start, end, mark in parts:
            start = max(start, self._given)
            if start < end:
                out.append((self._line[start:end], mark))
                self._given = end
        if whole:
            self._line, self._given, self._begins = "", 0, True
        elif certain:
            self._line = self._line[certain:]
            self._given -= certain
            self._begins = False
        return out

    def _read(self, whole):
        """([(start, end, mark or None)] of the line, up to where it is
        certain)."""
        line = self._line
        everything = [(0, len(line), None)]
        if self._waits and not whole and not self._code_ends():
            return [(0, self._first_mark(self._given), None)], 0
        self._waits = False
        if self._fence is not None:
            ends = whole and _FENCE_ENDS.fullmatch(line.rstrip("\n"))
            if ends and ends.group(1).startswith(self._fence):
                self._fence = None
            return everything, 0
        if self._begins:
            fence = _FENCE.match(line)
            if (fence and "`" in fence.group(1)
                    and line.find("`", fence.end()) >= 0):
                fence = None    # ```code``` in a line
            if fence and whole:
                self._fence = fence.group(1)
                return everything, 0
            if not whole and (fence or _FENCE_BEGINS.fullmatch(line)):
                return [(0, self._first_mark(self._given), None)], 0
        return self._read_words(whole)

    def _read_words(self, whole):
        line, parts, at, runs = self._line, [], 0, {}
        while found := _MARK_OR_BACKTICKS.search(line, at):
            if found.group().startswith("<"):
                parts += [(at, found.start(), None),
                          (found.start(), found.end(), found)]
                at = found.end()
                continue
            if not runs:
                for ticks in _BACKTICKS.finditer(line, found.start()):
                    runs.setdefault(len(ticks.group()), []).append(
                        ticks.start())
            until = self._end_of_code(found, runs, whole)
            if until is None:
                self._waits = True
                self._ticks, self._last_ticks, self._looked = 0, 0, 1
                parts.append((at, self._first_mark(found.start()), None))
                return parts, found.start()
            parts.append((at, until, None))
            at = until
        end = len(line) if whole else self._first_mark(at)
        parts.append((at, end, None))
        # A backslash decides about the backticks that may follow it.
        return parts, end if whole else end - len(
            _ESCAPED.search(line[at:end]).group())

    def _end_of_code(self, ticks, runs, whole):
        """Where the code ends that these backticks begin, or where they do
        if they begin none; None: that isn't certain yet. *runs*: where the
        line has as many backticks in a row, by their number."""
        number = len(ticks.group())
        same = runs[number]
        after = bisect.bisect_right(same, ticks.start())
        if after < len(same) and (
                whole or same[after] + number < len(self._line)):
            return same[after] + number
        return ticks.end() if whole else None

    def _code_ends(self):
        """Whether what arrived since the last time ends the code that the
        line's first backticks may have begun."""
        line = self._line
        while self._looked < len(line):
            if self._last_ticks is None:
                self._last_ticks = line.find("`", self._looked)
                if self._last_ticks < 0:
                    self._last_ticks, self._looked = None, len(line)
                    break
                self._looked = self._last_ticks
            more = _BACKTICKS.match(line, self._looked)
            if more:
                self._looked = more.end()
                continue
            number = self._looked - self._last_ticks
            self._last_ticks = None
            if number == self._ticks:
                return True
            self._ticks = self._ticks or number
        return False

    def _first_mark(self, at):
        """Where the first mark after *at* begins, or what may become one."""
        mark = _ANY_MARK.search(self._line, at)
        if mark:
            return mark.start()
        begins = self._line.rfind("<", at)
        if begins >= 0 and _BEGINNING.fullmatch(self._line, begins):
            return begins
        return len(self._line)


def _joined(pieces):
    """The pieces next to each other in the same language as one."""
    out = []
    for piece, code in pieces:
        if out and out[-1][1] == code:
            out[-1][0].append(piece)
        elif piece:
            out.append(([piece], code))
    return [("".join(parts), code) for parts, code in out]


# In a longer text nothing counts as a mark: reading 1,000,000 characters takes
# up to half a second. An entry holds 200,000 (node_split.MARKED_CHAR_CAP); a
# longer paste is cut into such parts, and in those the marks count again.
MOST_CHARS = 1_000_000


def _parts(text):
    """[(written, the code of the mark that begins here, None for words, ""
    for a mark that ends)] of a stored text."""
    if ("</" not in text or len(text) > MOST_CHARS
            or not _CLOSING.search(text)):
        return [(text, None)]
    scanner = _Scanner()
    parts = scanner.feed(text) + scanner.close()
    waiting, begins, ends = [], {}, set()
    for n, (written, mark) in enumerate(parts):
        if mark is None or mark.group(3) is not None:
            continue            # words, or without its ">"
        right = _RIGHT.fullmatch(written)
        if not mark.group(1):
            waiting.append((n, _code(mark.group(2)) if right else None))
        elif waiting and right:
            opened, code = waiting.pop()
            if code is not None:
                begins[opened] = code
                ends.add(n)
    return [(written, begins.get(n, "" if n in ends else None))
            for n, (written, _mark) in enumerate(parts)]


def _pieces(text):
    """[(piece, its code or None)] of a stored text; joined, the pieces are
    the text people see."""
    out, inside = [], [None]
    for written, code in _parts(text):
        if code is None:
            out.append((written, inside[-1]))
        elif code:
            inside.append(code)
        else:
            inside.pop()
    return _joined(out)


def visible(text):
    """A stored text without its marks: what people see of it."""
    if not text or "</" not in text:
        return text
    return "".join(piece for piece, _code in _pieces(text))


def for_model(text):
    """A stored text for a model that reads it: with the marks that a voice
    would heed, each in the one form ``MarkReader`` writes. Those around
    nothing, or around one another, are gone. So the model reads nothing
    but languages beyond what people see, whoever wrote the text. What a
    model wrote is stored in this form already."""
    if not text or "</" not in text:
        return text
    pieces = _pieces(text)
    shown, out = "".join(piece for piece, _code in pieces), _written(pieces)
    return out if visible(out) == shown else shown


def without_any(text):
    """*text* without everything that is written like a mark, also where
    none counts (in code, without its pair, in a text over MOST_CHARS): for
    a check that has to hold for the text's parts and after an edit too."""
    return _RIGHT.sub("", text or "")


def raw_place(raw, place):
    """The place in the stored text *raw* of a *place* in the text people
    see. It is never inside a mark, and between a passage and its marks it
    is outside of them."""
    if place <= 0:
        return 0
    at = 0
    for written, code in _parts(raw):
        if code is None:
            if place <= 0:
                break
            if place < len(written):
                return at + place
            place -= len(written)
        elif code and place <= 0:
            break
        at += len(written)
    return at


def _written(pieces):
    """The stored text of [(piece, its code or None)]."""
    return "".join(
        piece if code is None or not any(map(str.isalnum, piece))
        else f"<lang {code}>{piece}</lang>" for piece, code in _joined(pieces))


def _cut(pieces, start, end):
    """The part from *start* to *end* of [(piece, code)]."""
    out, at = [], 0
    for piece, code in pieces:
        out.append((piece[max(start - at, 0):max(end - at, 0)], code))
        at += len(piece)
    return [one for one in out if one[0]]


def carried(raw, text):
    """*text*, what people see of the stored text *raw* after a change to
    it, with the marks of all that stands before and after the change. One
    around the whole change goes on around it."""
    before = visible(raw)
    if before == text:
        return raw
    if before == raw or visible(text) != text:
        return text
    shorter = min(len(before), len(text))
    start = len(os.path.commonprefix([before, text]))
    end = len(os.path.commonprefix(
        [before[::-1][:shorter - start], text[::-1][:shorter - start]]))
    pieces = _pieces(raw)
    on_both_sides = {code for _piece, code in _cut(
        pieces, max(start - 1, 0), len(before) - end + 1)}
    around = (on_both_sides.pop()
              if start and end and len(on_both_sides) == 1 else None)
    # A changed word is in the language it began in ("řeka", "řeky").
    begun = start
    if start and text[start - 1].isalnum():
        begun = _WORD.match(text, start, len(text) - end).end()
    while (0 < end < len(text) and text[len(text) - end].isalnum()
           and text[len(text) - end - 1].isalnum()):
        end -= 1
    first = _cut(pieces, 0, start)
    new = _written(first + [
        (text[start:begun], first[-1][1] if first else None),
        (text[begun:len(text) - end], around)
    ] + _cut(pieces, len(before) - end, len(before)))
    return new if visible(new) == text else text


def replaced(raw, start, end, new):
    """The stored text *raw* with *new* in place of what people see from
    *start* to *end* (a model's edit of an artifact). Every mark outside
    the change stays as it is written:

    * a passage that is changed as a whole loses its marks;
    * a change inside a passage stays inside it;
    * a passage the change begins or ends in keeps its marks around the
      rest of it, and *new* is outside.

    What *new* repeats of the old text at its beginning and end is not
    changed; a word is changed as a whole."""
    before = visible(raw)
    after = before[:start] + new + before[end:]
    old = before[start:end]
    if old == new:
        return raw

    def in_word(text, at):
        return text[at - 1:at].isalnum() and text[at:at + 1].isalnum()

    same = len(os.path.commonprefix([old, new]))
    rest = (len(before) - end) + len(os.path.commonprefix(
        [old[same:][::-1], new[same:][::-1]]))
    start += same
    while start and (in_word(before, start) or in_word(after, start)):
        start -= 1
    while rest and (in_word(before, len(before) - rest)
                    or in_word(after, len(after) - rest)):
        rest -= 1
    end, new = len(before) - rest, after[start:len(after) - rest]

    # [where it begins, where it ends] of each passage in what people see,
    # and for each mark its passage.
    passages, inside, of_mark, at = [], [], [], 0
    parts = _parts(raw)
    for written, code in parts:
        if code is None:
            at += len(written)
        elif code:
            inside.append(len(passages))
            passages.append([at, at])
            of_mark.append(inside[-1])
        else:
            passages[inside[-1]][1] = at
            of_mark.append(inside.pop())

    def gone(first, last):
        if start <= first and last <= end:
            return True
        return (first < end and last > start and not any(map(
            str.isalnum, before[first:min(last, start)]
            + before[max(first, end):last])))

    head, tail, at, of_mark = [], [], 0, iter(of_mark)
    for written, code in parts:
        if code is None:
            head.append(written[:max(start - at, 0)])
            tail.append(written[max(end - at, 0):])
            at += len(written)
            continue
        first, last = passages[next(of_mark)]
        if gone(first, last):
            continue
        if code:
            ahead = first < start or first == start < end
        else:
            ahead = last < end or last == end == start
        (head if ahead else tail).append(written)
    out = "".join(head) + new + "".join(tail)
    return out if visible(out) == after else after


def edited(raw, text, base=None):
    """What is stored when a person saves *text* over the stored *raw*.
    *base*: the text their form was opened on. When that is the one with
    marks, the marks are theirs to change; otherwise the form doesn't show
    any, and those outside the change stay."""
    return text if base is not None and base == raw else carried(raw, text)


def in_parts(raw, cap, most):
    """The stored text *raw* cut into parts of which people see at most
    *cap* characters, and which are at most *most* long with their marks;
    each after the last newline there is room for. Marks around nothing are
    gone, and passages next to each other in the same language are one."""
    pieces = _pieces(raw)
    seen = "".join(piece for piece, _code in pieces)
    parts, start, n, within = [], 0, 0, 0
    while start < len(seen):
        end = start + _reach(pieces, n, within, cap, most)
        if end < len(seen):
            newline = seen.rfind("\n", start, end)
            if newline >= 0:
                end = newline + 1
        part, left = [], end - start
        while left:
            piece, code = pieces[n]
            words = piece[within:within + left]
            part.append((words, code))
            left -= len(words)
            within += len(words)
            if within == len(piece):
                n, within = n + 1, 0
        text, shown = _written(part), seen[start:end]
        parts.append(text if text == shown or visible(text) == shown
                     else shown)
        start = end
    return parts or [seen]


def _reach(pieces, n, within, cap, most):
    """How many characters from the place *within* the piece *n* on there is
    room for."""
    reach = 0
    for piece, code in itertools.islice(pieces, n, None):
        marks = 0 if code is None else len(f"<lang {code}></lang>")
        more = min(len(piece) - within, cap - reach, most - marks)
        if more <= 0:
            break
        reach += more
        most -= marks + more
        within = 0
    return max(reach, 1)


# ── What a model writes ─────────────────────────────────────────────────

class _Open:
    """A mark that was opened: its code, whether it was closed, and whether
    it still counts for the voice."""

    def __init__(self, code):
        self.code, self.closed, self.heard = code, False, True


# So many marks inside each other count; a model that never closes its marks
# would otherwise have each word looked up in all of them.
DEEPEST = 20


class MarkReader:
    """Takes the marks out of a reply that arrives in pieces. ``feed`` and
    ``close`` return (the text without marks, the same for the voice:
    ``tagged``). ``stored`` is then the text to store."""

    def __init__(self):
        self._scanner = _Scanner()
        self._open = []
        self._deeper = 0        # how many more are open: they don't count
        self._read = []         # [(words, the marks open around them)]
        self._tagger = _Tagger()
        self._blank = False     # the line that is being read, so far

    def feed(self, text):
        return self._take(self._scanner.feed(text))

    def close(self, cut=False):
        """The text is complete, or was *cut* off. The beginning of a mark
        that stands at its end goes too, but no words after it: the model
        may have forgotten the ">"."""
        rest = self._scanner.close()
        if rest and rest[-1][1] is None:
            words = rest[-1][0]
            begins = words.rfind("<")
            if begins >= 0 and _BEGINNING.fullmatch(words, begins) and (
                    cut or words[begins:].strip("< \t")):
                mark = _WITHOUT_ITS_END.match(words, begins)
                if mark is None or cut and len(words[begins:].split()) < 3:
                    behind = ""     # perhaps half a language
                else:
                    behind = words[mark.end():]
                rest[-1] = words[:begins] + behind, None
        plain, spoken = self._take(rest)
        return plain, spoken + self._tagger.close()

    @property
    def stored(self):
        plain = "".join(words for words, _marks in self._read)
        text = _written((words, next(
            (one.code for one in reversed(marks) if one.closed and one.code),
            None)) for words, marks in self._read)
        # Two pieces of code around a mark can become another one without it.
        return text if visible(text) == plain else plain

    def _take(self, parts):
        plain, spoken = [], []
        for words, mark in parts:
            if mark is None:
                plain.append(words)
                spoken.append(self._heard(words))
                self._read.append((words, tuple(self._open)))
            elif not (mark.group(1) or mark.group(3)):
                # One without its ">" counts as if it had it.
                if len(self._open) < DEEPEST:
                    self._open.append(_Open(_code(
                        mark.group(2) or mark.group(4) or "")))
                else:
                    self._deeper += 1
            elif self._deeper:
                self._deeper -= 1
            elif self._open:
                self._open.pop().closed = True
        return "".join(plain), "".join(spoken)

    def _heard(self, words):
        """*words* for the voice. An open mark counts for it up to the next
        empty line only: one the model forgets to close would have the rest
        of the reply read in its language."""
        out = []
        for line in _LINE.findall(words):
            self._blank = self._blank and not line.strip()
            if self._blank and line.endswith("\n"):
                for mark in self._open:
                    mark.heard = False
            out.append(self._tagger.feed(line, next(
                (one.code for one in reversed(self._open)
                 if one.code and one.heard), None)))
            self._blank = self._blank or line.endswith("\n")
        return "".join(out)


def written(text, cut=False):
    """What a model wrote, as it is stored: its right marks written in one
    way, the others gone."""
    if "<" not in (text or ""):
        return text
    reader = MarkReader()
    reader.feed(text)
    reader.close(cut)
    return reader.stored


def _without(value):
    if isinstance(value, str):
        return visible(written(value))
    if isinstance(value, dict):
        # An edit's old_text is looked for, never stored: as_shown.
        return {key: one if key == "old_text" and isinstance(one, str)
                else _without(one) for key, one in value.items()}
    if isinstance(value, list):
        return [_without(one) for one in value]
    return value


def of_answer(response, keep=True):
    """A model's answer (llm_providers' dict) with its text as it is stored,
    or without marks (not *keep*), and none in what it gives its tools."""
    if response is None:
        return response
    text = written(response.get("content"), bool(response.get("truncated")))
    out = {**response, "content": text if keep else visible(text)}
    if response.get("tool_calls"):
        out["tool_calls"] = [
            {**call, "input": _without(call["input"])}
            if isinstance(call, dict) and "input" in call else call
            for call in response["tool_calls"]]
    return out


def as_shown(text, quoted):
    """*quoted*, a passage a model copied from the stored form of *text*
    (what people see), the way it stands in *text*: without its marks,
    also without half a pair. A mark a person never closed is in *text*
    itself."""
    whole = visible(quoted)
    return whole if whole in text else visible(written(quoted))


# ── Through the steps of reading aloud ──────────────────────────────────

# A tag is the code in noncharacters: one of U+FDD0 to U+FDE9 for each letter,
# U+FDEB after the last. No text and no part of a tag looks like one, and the
# request would leave the signs out if one were forgotten
# (azure_speech._NOT_IN_XML). Without letters it ends a passage inside a word.
_TAG_ENDS = "\ufdeb"
_TAG = re.compile("([\ufdd0-\ufde9]{0,5}\ufdeb)")
_TAG_SIGNS = re.compile("[\ufdd0-\ufdef]")


def _tag(code):
    return "".join(chr(0xFDD0 + ord(letter) - 97)
                   for letter in (code or "").replace("-", "").lower()
                   ) + _TAG_ENDS


def _of_tag(tag):
    """The code in a tag. A language has two letters or three and a region
    two, so their number tells them apart, but for four: "xxYY"."""
    letters = "".join(chr(ord(sign) - 0xFDD0 + 97) for sign in tag[:-1])
    if len(letters) > 3:
        return f"{letters[:-2]}-{letters[-2:].upper()}"
    return letters or None


# What may stand before a word's first letter. After anything else (a link's
# address, a quote marker, code) the word is left alone: a tag in it could
# change what the steps take it for.
_BEFORE_A_WORD = frozenset("\"'“”„‚‘’«»‹›([*_~¿¡—–-…「『（")
# A word can change its language after one of these ("řeka/Fluss"), or where
# a script that writes no spaces begins or ends ("これはhelloです"). Any other
# word has one: that of its first letter ("teamu", "řeka's").
_INSIDE_A_WORD = frozenset("-–—/")
_NO_SPACES = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1100-\u11ff\u1780-\u17ff\u3040-\u30ff"
    "\u3130-\u318f\u3400-\u9fff\uac00-\ud7a3]")
_ENDS_WITHOUT_A_SPACE = frozenset("。！？、，")
_LIST_NUMBER = re.compile(r"\d{1,9}[.)]")
_LIKE_AN_ADDRESS = re.compile(r"[./@:]\w")
_LINE_SYNTAX = frozenset(">*-+•")


def _changes(before, sign):
    """Whether a word can change its language between these two signs."""
    return before in _INSIDE_A_WORD or before.isalnum() and bool(
        _NO_SPACES.match(before) or _NO_SPACES.match(sign))


class _Tagger:
    """Puts the tag of its language before each word of a marked passage. A
    word is held back until it is complete; everything unmarked goes
    through at once."""

    def __init__(self):
        self._word = []         # what went out of the word so far
        self._held = []         # [(sign, code)] from its first marked one
        self._line_start = True
        self._line_alone = False    # a heading or a fence: no tags

    def feed(self, text, code):
        out = []
        for sign in _TAG_SIGNS.sub("", text):
            if sign.isspace():
                out.append(self._end_of_word())
                out.append(sign)
                if sign == "\n":
                    self._line_start, self._line_alone = True, False
            elif self._held or (code is not None and sign.isalnum()):
                self._held.append((sign, code))
                if sign in _ENDS_WITHOUT_A_SPACE:
                    out.append(self._end_of_word())
            else:
                self._word.append(sign)
                out.append(sign)
        return "".join(out)

    def close(self):
        return self._end_of_word()

    def _end_of_word(self):
        before, held = "".join(self._word), self._held
        self._word, self._held = [], []
        word = before + "".join(sign for sign, _code in held)
        if not word:
            return ""
        first = self._line_start
        self._line_start = first and _LINE_SYNTAX.issuperset(word)
        if first and word.startswith(("#", ":::")):
            self._line_alone = True
        if not held or not self._may_have_tags(before, held, word, first):
            return word[len(before):]
        out, now, last = [], None, before[-1:]
        for n, (sign, code) in enumerate(held):
            if sign.isalnum() and code != now:
                if n == 0 or _changes(last, sign):
                    out.append(_tag(code))
                now = code
            out.append(sign)
            last = sign
        return "".join(out)

    def _may_have_tags(self, before, held, word, first):
        if (self._line_alone or "<" in word
                or first and _LIST_NUMBER.fullmatch(word)):
            return False
        if any(map(str.isalnum, before)):
            return _changes(before[-1], held[0][0])
        if before.endswith("["):
            # A link's words, not a checkbox, a time or an address.
            return (len(word) > len(before) + 2 and held[0][0].isalpha()
                    and not _LIKE_AN_ADDRESS.search(word.split("](")[0]))
        return _BEFORE_A_WORD.issuperset(before)


def tagged(text):
    """A stored entry for the voice."""
    pieces = _pieces(text)
    if all(code is None for _piece, code in pieces):
        # Not *text*: it may have marks around nothing.
        return "".join(piece for piece, _code in pieces)
    tagger = _Tagger()
    return "".join(tagger.feed(piece, code)
                   for piece, code in pieces) + tagger.close()


def untagged(text):
    return _TAG_SIGNS.sub("", text)


def read_tags(text):
    """[(piece, its code or None)] of a tagged text; joined, the pieces are
    the text without tags. A passage goes from its first tagged word to the
    end of the last one; signs between two of its words are in it."""
    if not _TAG_SIGNS.search(text):
        return [(text, None)]
    out, gap = [], ""

    def add(piece, code):
        if out and out[-1][1] == code:
            out[-1][0].append(piece)
        elif piece:
            out.append(([piece], code))
    for word in re.findall(r"\s+|\S+", text):
        before, *rest = _TAG.split(word)
        gap += untagged(before)
        for tag, piece in zip(rest[::2], rest[1::2]):
            code = _of_tag(tag)
            within = out and out[-1][1] == code and not any(
                sign.isalpha() for sign in gap)
            add(gap, code if within else None)
            gap = ""
            add(untagged(piece), code)
    add(gap, None)
    return [("".join(pieces), code) for pieces, code in out]
