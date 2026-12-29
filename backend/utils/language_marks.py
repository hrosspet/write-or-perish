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
window (its own field, ``raw_content``), the model that reads the thread, the
voice, and the person's own download.

**What counts as a mark** in a stored text: a complete pair with the code of a
language, ``<lang cs>…</lang>`` or ``<lang pt-BR>…</lang>``, also one inside
another; not in code (a fenced block or backticks on one line). Anything else
is ordinary text and is shown.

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

# Also wrong ones: <lang>, <lang="cs">, < /LANG>. One line, a few signs.
_MARK = re.compile(r"<[ \t]?(/?)[ \t]?lang(?![A-Za-z])([^<>\n`]{0,60})>",
                   re.IGNORECASE)
# The beginning of a mark whose rest may still come.
_BEGINNING = re.compile(
    r"<[ \t]?/?[ \t]?(?:l(?:a(?:n(?:g(?:[^A-Za-z<>\n`][^<>\n`]{0,59})?)?)?)?)?",
    re.IGNORECASE)
# The only two forms that count in a stored text.
_RIGHT = re.compile(
    r"</lang>|<lang +[a-z]{2,3}(?:[-_][a-z0-9]{2,8})*>", re.IGNORECASE)
_CLOSING = re.compile("</lang>", re.IGNORECASE)
# "cs", "pt-BR"; of "es-419" and the like the language only.
_CODE = re.compile(
    r"(?<![A-Za-z])([A-Za-z]{2,3})(?:[-_]([A-Za-z0-9]{2,8}))*\W*$")
_SCRIPT = {"hant": "TW", "hans": "CN"}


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


# A line that begins a block of code, and what can still become one.
_BEFORE_FENCE = r"[ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?"
_FENCE = re.compile(_BEFORE_FENCE + r"(`{3,}|~{3,})")
_FENCE_BEGINS = re.compile(
    r"[ \t>]*(?:(?:[-*+]|\d{1,9}[.)]?)(?:[ \t]+|$))?(?:`*|~*)")
_FENCE_ENDS = re.compile(r"[ \t>]*(`{3,}|~{3,})[ \t]*")
_MARK_OR_BACKTICKS = re.compile(_MARK.pattern + r"|(?<![\\`])`+",
                                re.IGNORECASE)
_ESCAPED = re.compile(r"(?:\\`*)?\Z")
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
        if self._fence is not None:
            ends = whole and _FENCE_ENDS.fullmatch(line.rstrip("\n"))
            if ends and ends.group(1).startswith(self._fence):
                self._fence = None
            return everything, 0
        if self._begins:
            fence = _FENCE.match(line)
            if fence and "`" in fence.group(1) and "`" in line[fence.end():]:
                fence = None    # ```code``` in a line
            if fence and whole:
                self._fence = fence.group(1)
                return everything, 0
            if not whole and (fence or _FENCE_BEGINS.fullmatch(line)):
                return [(0, self._first_mark(0), None)], 0
        return self._read_words(whole)

    def _read_words(self, whole):
        line, parts, at = self._line, [], 0
        while found := _MARK_OR_BACKTICKS.search(line, at):
            if found.group().startswith("<"):
                parts += [(at, found.start(), None),
                          (found.start(), found.end(), found)]
                at = found.end()
                continue
            until = self._end_of_code(found, whole)
            if until is None:
                parts.append((at, self._first_mark(found.start()), None))
                return parts, found.start()
            parts.append((at, until, None))
            at = until
        end = len(line) if whole else self._first_mark(at)
        parts.append((at, end, None))
        # A backslash decides about the backticks that may follow it.
        return parts, end if whole else end - len(
            _ESCAPED.search(line[at:end]).group())

    def _end_of_code(self, ticks, whole):
        """Where the code ends that these backticks begin, or where they do
        if they begin none; None: that isn't certain yet."""
        line, number = self._line, len(ticks.group())
        if ticks.end() < len(line):
            for closing in re.finditer("`+", line[ticks.end():]):
                end = ticks.end() + closing.end()
                if len(closing.group()) == number and (
                        whole or end < len(line)):
                    return end
        return ticks.end() if whole else None

    def _first_mark(self, at):
        """Where the first mark after *at* begins, or what may become one."""
        mark = _MARK.search(self._line, at)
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


def _pieces(text):
    """[(piece, its code or None)] of a stored text; joined, the pieces are
    the text people see."""
    if "</" not in text or not _CLOSING.search(text):
        return [(text, None)]
    scanner = _Scanner()
    parts = scanner.feed(text) + scanner.close()
    waiting, begins, ends = [], {}, set()
    for n, (written, mark) in enumerate(parts):
        if mark is None:
            continue
        right = _RIGHT.fullmatch(written)
        if not mark.group(1):
            waiting.append((n, _code(mark.group(2)) if right else None))
        elif waiting and right:
            opened, code = waiting.pop()
            if code is not None:
                begins[opened] = code
                ends.add(n)
    out, inside = [], [None]
    for n, (written, _mark) in enumerate(parts):
        if n in begins:
            inside.append(begins[n])
        elif n in ends:
            inside.pop()
        else:
            out.append((written, inside[-1]))
    return _joined(out)


def visible(text):
    """A stored text without its marks: what people see of it."""
    if not text or "</" not in text:
        return text
    return "".join(piece for piece, _code in _pieces(text))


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
    while end and text[-end].isalnum() and text[:-end][-1:].isalnum():
        end -= 1
    first = _cut(pieces, 0, start)
    new = _written(first + [
        (text[start:begun], first[-1][1] if first else None),
        (text[begun:len(text) - end], around)
    ] + _cut(pieces, len(before) - end, len(before)))
    return new if visible(new) == text else text


def shared_out(raw, parts):
    """The stored text of each of *parts*, into which the text people see of
    *raw* was cut."""
    pieces, out, at = _pieces(raw), [], 0
    for part in parts:
        text = _written(_cut(pieces, at, at + len(part)))
        out.append(text if visible(text) == part else part)
        at += len(part)
    return out


# ── What a model writes ─────────────────────────────────────────────────

class _Open:
    """A mark that was opened: its code, whether it was closed, and whether
    it still counts for the voice."""

    def __init__(self, code):
        self.code, self.closed, self.heard = code, False, True


class MarkReader:
    """Takes the marks out of a reply that arrives in pieces. ``feed`` and
    ``close`` return (the text without marks, the same for the voice:
    ``tagged``). ``stored`` is then the text to store."""

    def __init__(self):
        self._scanner = _Scanner()
        self._open = []
        self._read = []         # [(words, the marks open around them)]
        self._tagger = _Tagger()
        self._blank = False     # the line that is being read, so far

    def feed(self, text):
        return self._take(self._scanner.feed(text))

    def close(self, cut=False):
        """The text is complete, or was *cut* off. The beginning of a mark
        that stands at its end goes too."""
        rest = self._scanner.close()
        if rest and rest[-1][1] is None:
            words = rest[-1][0]
            begins = words.rfind("<")
            if begins >= 0 and _BEGINNING.fullmatch(words, begins) and (
                    cut or words[begins:].strip("< \t")):
                rest[-1] = words[:begins], None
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
            elif not mark.group(1):
                self._open.append(_Open(_code(mark.group(2))))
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
        return {key: _without(one) for key, one in value.items()}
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
        self._word = ""         # what went out of the word so far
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
                self._word += sign
                out.append(sign)
        return "".join(out)

    def close(self):
        return self._end_of_word()

    def _end_of_word(self):
        before, held = self._word, self._held
        self._word, self._held = "", []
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
    """A stored entry for the voice; without marks *text* itself."""
    pieces = _pieces(text)
    if all(code is None for _piece, code in pieces):
        return text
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
