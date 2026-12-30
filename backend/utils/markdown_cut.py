"""Cutting a Markdown text in two at a place given in characters, so that
both halves are proper Markdown and no word is lost or stands twice.

``cut_markdown(text, at)`` returns (before, after). The cut goes to the
nearest place between two words. Emphasis and links that are open there are
closed in the first half and opened again in the second. A code span, an
image, a table and a code block are never cut: the place moves to their
nearer end. The rest of a list item becomes a paragraph, and the items after
it a list that goes on counting. ``cut_place(text, at)`` is the place of that
cut in the text as it is.

Used for an answer that somebody interrupted (utils/interrupted). Pure
functions of the text.
"""
import re
import unicodedata

_FENCE_RE = re.compile(r"^\s*(?:>\s?)*\s*(?:(?:[-*+]|\d{1,9}[.)])\s+)*"
                       r"(`{3,}|~{3,})")
_TABLE_RULE_RE = re.compile(
    r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_DEFINITION_RE = re.compile(r"^ {0,3}\[(?!\^)([^\]\n]+)\]:\s*\S+.*$", re.M)
# What stands before a line's own text.
_QUOTE_RE = re.compile(r"[ \t]*>[ ]?")
_ITEM_RE = re.compile(r"([ \t]*)([-*+]|\d{1,9}[.)])([ \t]+|$)(\[[ xX]\][ \t]+)?")
_HEADING_RE = re.compile(r"[ \t]{0,3}#{1,6}[ \t]+")
_RULE_RE = re.compile(r"^[ \t]*(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}"
                      r"|(?:_[ \t]*){3,}|={2,}[ \t]*)$")
# A paragraph may not begin like this, or it is no paragraph any more.
_BLOCK_START_RE = re.compile(
    r"(?:(\d{1,9})([.)])(?=\s|$)|([-+*])(?=\s|$)|(#)(?=#{0,5}(?:\s|$))"
    r"|(>)|(=)(?==*\s*$)|(-)(?=[- ]*$)|(~)(?=~~))")
_URL_RE = re.compile(r"https?://[^\s<\]]{2,}")
_HAS_WORDS_RE = re.compile(r"[^\W_]")
_ESCAPABLE = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def cut_markdown(text, at):
    """(before, after): *text* cut near its character *at*. One of the two
    is "" when there are no words on that side."""
    text = text or ""
    place, before, after = _placed(text, at)
    if place == 0:
        return "", text.strip()
    if place == len(text):
        return text.strip(), ""
    return _with_definitions(text, before.rstrip(), after.strip("\n").rstrip())


def cut_place(text, at):
    """Where ``cut_markdown`` cuts: a place in *text* between two words. 0
    or the text's length when there are no words on that side."""
    return _placed(text or "", at)[0]


def words_after(text, at):
    """How many words of *text* stand after the place between two words
    that is nearest to *at*."""
    rest = text[_place_between_words(text, at, 0, len(text)):]
    rest = _DEFINITION_RE.sub("", rest)
    count, start = 0, 0
    for place in range(1, len(rest) + 1):
        if _is_between_words(rest, place, 0, len(rest)):
            count += bool(_HAS_WORDS_RE.search(rest, start, place))
            start = place
    return count


def _placed(text, at):
    """(place, before, after) of the cut near *at*."""
    at = max(0, min(int(at), len(text)))
    if not _has_words(text[:at]):
        # Not one word yet, or only the first letters of one.
        at = _place_between_words(text, at, 0, len(text))
        if not _has_words(text[:at]):
            return 0, "", text
    if not _has_words(text[at:]):
        return len(text), text, ""
    place, before, after = _cut(text, at)
    if not _has_words(before):
        return 0, "", text
    if not _has_words(after):
        return len(text), text, ""
    return place, before, after


def _has_words(text):
    return bool(_HAS_WORDS_RE.search(_DEFINITION_RE.sub("", text)))


# ── Blocks ───────────────────────────────────────────────────────────────

class _Line:
    """One line, with what stands before its text: quote marks, list marks,
    a heading's mark."""

    def __init__(self, text, start, end, above=None):
        self.start, self.end = start, end  # without the line break
        line = text[start:end]
        at, self.quotes, self.item, self.heading = 0, 0, False, ""
        self.content = 0  # the column where the innermost item's text begins
        while True:
            quote = _QUOTE_RE.match(line, at)
            if quote:
                self.quotes += 1
                self.content = 0
                at = self.quoted = quote.end()
                continue
            item = _ITEM_RE.match(line, at)
            if (item and not _RULE_RE.match(line[at:])
                    and not self._goes_on(above, item, line)):
                self.item = True
                at = item.end()
                # A task's box is its text, for the indent of what follows.
                self.content = (item.end(3) if item.group(3).strip(" \t") == ""
                                else item.end(2)) - (
                    self.quoted if self.quotes else 0)
                continue
            break
        heading = _HEADING_RE.match(line, at)
        if heading:
            self.heading = heading.group(0).strip() + " "
            at = heading.end()
        else:
            at += len(line[at:]) - len(line[at:].lstrip(" \t"))
        self.text = start + at  # where its own text begins
        self.blank = not line[at:].strip()
        # Whether it is in a list.
        self.listed = self.item or bool(above and above.listed and (
            self.blank or not above.blank or line[:1] in " \t"))
        self.column = (self.content if self.item
                       else above.column if self.listed else 0)
        self.rule = bool(_RULE_RE.match(line[at:])) and not self.blank

    def _goes_on(self, above, item, line):
        """Whether the paragraph *above* goes on although this looks like a
        list: only one that counts from 1 may begin there. (The next item
        of its own list is less indented than its text.)"""
        if above is None or above.blank or above.heading or above.rule \
                or self.item or above.quotes != self.quotes:
            return False
        indent = item.end(1) - (self.quoted if self.quotes else 0)
        if indent < above.column:
            return False
        return (item.group(2)[:-1] not in ("", "1")
                or not line[item.end():].strip())

    @property
    def begins(self):
        """Whether it cannot go on with the paragraph before it."""
        return self.item or bool(self.heading) or self.blank


def _lines(text):
    lines, start = [], 0
    for piece in text.split("\n"):
        lines.append(_Line(text, start, start + len(piece),
                           lines[-1] if lines else None))
        start += len(piece) + 1
    return lines


def _uncut_blocks(text, lines):
    """(first, last) line numbers of the code blocks, tables and lines
    that hold a link's address."""
    blocks, i = [], 0
    while i < len(lines):
        line = text[lines[i].start:lines[i].end]
        fence = _FENCE_RE.match(line)
        if fence:
            mark, j = fence.group(1), i + 1
            while j < len(lines):
                inside = text[lines[j].text:lines[j].end].strip()
                if (inside.startswith(mark)
                        and not inside.strip(mark[0])):
                    break
                j += 1
            blocks.append((i, min(j, len(lines) - 1)))
            i = j + 1
            continue
        rule = (text[lines[i + 1].text:lines[i + 1].end]
                if i + 1 < len(lines) else "")
        if "|" in line and "|" in rule + line and "-" in rule \
                and _TABLE_RULE_RE.match(rule) and "|" in rule:
            j = i + 2
            while j < len(lines) and not lines[j].blank \
                    and "|" in text[lines[j].start:lines[j].end]:
                j += 1
            blocks.append((i, j - 1))
            i = j
            continue
        if _DEFINITION_RE.match(line):
            blocks.append((i, i))
        i += 1
    return blocks


def _cut(text, at):
    lines = _lines(text)
    number = next(i for i, line in enumerate(lines) if at <= line.end)
    for first, last in _uncut_blocks(text, lines):
        if first <= number <= last:
            start, end = lines[first].start, lines[last].end
            if at - start < end - at:
                return _between(text, lines, first)
            return _between(text, lines, last + 1)
    line = lines[number]
    if line.blank or line.rule:
        return _between(text, lines, number)
    # The paragraph (heading, item) it is in: its first and last line.
    first = last = number
    while not lines[first].begins and first > 0 and not (
            lines[first - 1].blank or lines[first - 1].heading
            or lines[first - 1].rule
            or lines[first - 1].quotes > lines[first].quotes == 0
            and text[lines[first].start:lines[first].text].strip()):
        first -= 1
    while last + 1 < len(lines) and not lines[last].heading and not (
            lines[last + 1].begins or lines[last + 1].rule
            or _FENCE_RE.match(text[lines[last + 1].start:lines[last + 1].end])
            or lines[last + 1].quotes > lines[last].quotes):
        last += 1
    start, end = lines[first].text, lines[last].end
    if end - start > _LONGEST_CUT:
        return _between(text, lines, first if at - start < end - at
                        else last + 1)
    known = _marks(text, start, end)
    shown = _shown(text, start, end, known, {
        i for line in lines[first + 1:last + 1]
        for i in range(line.start, line.text)})
    for near in _places(text, at, start, end):
        place, spans, loose = _outside_of_marks(text, near, start, end, known)
        if not _has_words(text[start:place]):
            return _between(text, lines, first)
        if not _has_words(text[place:end]):
            return _between(text, lines, last + 1)
        begun, rest = _halves(text, lines, first, last, place, spans, loose)
        joined = "\n".join(rest)
        own = "\n".join(
            line[(lines[first + i].text - lines[first + i].start) if i else 0:]
            for i, line in enumerate(begun.split("\n")))
        # Marks that were nested in an unusual way can mean something else
        # when they are cut: then the next place.
        if (_shown(own, 0, len(own)) + _shown(joined, 0, len(joined))
                == shown):
            break
    else:
        return _between(text, lines, first if at - start < end - at
                        else last + 1)
    head = lines[first]
    quote = "> " * head.quotes
    rest = [quote + (head.heading if i == 0 else "") + line
            for i, line in enumerate(rest)]
    tail = _moved_left(text, lines[last + 1:], head.column)
    if tail and tail[0].strip(" >"):
        rest.append(quote.rstrip() if lines[last + 1].quotes else "")
    return place, text[:start] + begun, "\n".join(rest + tail)


# INTRODUCED HEURISTICS. So many places are tried in a paragraph before it
# is left whole, and one longer than this is not looked into at all (a
# spoken answer has a few hundred characters).
_MOST_PLACES = 12
_LONGEST_CUT = 5000


def _halves(text, lines, first, last, at, spans, loose):
    """The paragraph in lines *first* to *last*, cut at *at*: (its text up
    to there, the lines of the rest without their quote marks)."""
    def plain(begin, end):
        """With the marks that are only characters written so that they
        are not taken for the partner of one that is added here."""
        if not spans:
            return text[begin:end]
        return "".join(("\\" if i in loose else "") + text[i]
                       for i in range(begin, end))
    begun = plain(lines[first].text, at).rstrip() + "".join(
        span.close(text) for span in reversed(spans))
    pieces = [plain(max(at, line.text), line.end).strip(" \t")
              if i == 0 else plain(line.text, line.end)
              for i, line in enumerate(lines[_line_at(lines, at):last + 1])]
    pieces = [piece for piece in pieces if piece.strip()]
    opened = "".join(span.open(text) for span in spans)
    pieces[0] = opened + pieces[0] if opened else _as_text(pieces[0])
    return begun, pieces


def _shown(text, start, end, marks=None, quote_marks=()):
    """The characters a reader sees of a paragraph, without the spaces."""
    whole, spans, _ = marks or _marks(text, start, end)
    hidden = set(quote_marks) | {i for span in spans for i in (
        *range(span.outer, span.start), *range(span.end, span.after))}
    hidden |= {a for a, b in whole if b - a == 2 and text[a] == "\\"}
    return "".join(text[i] for i in range(start, end)
                   if i not in hidden and not text[i].isspace())


def _line_at(lines, at):
    return next(i for i, line in enumerate(lines) if at <= line.end)


def _between(text, lines, number):
    """(place, before, after) of a cut before line *number*."""
    if number >= len(lines):
        return len(text), text, ""
    place = lines[number].start
    return place, text[:place], "\n".join(
        _moved_left(text, lines[number:], None))


def _moved_left(text, lines, shift):
    """*lines* without the indent of the list they were in: *shift*
    columns, less from the first line on that has less. None: the first
    line's own."""
    out, is_list = [], False
    for line in lines:
        whole = text[line.start:line.end]
        if line.blank and not line.quotes:
            out.append("")
            continue
        # The indent counts within the quote.
        cut = line.quoted if line.quotes else 0
        mark, inside = whole[:cut], whole[cut:].replace("\t", "    ")
        if line.item and not is_list:
            is_list = True
            if out and out[-1].strip(" >"):
                # The paragraph above would go on with it.
                out.append(mark.strip())
        indent = len(inside) - len(inside.lstrip(" "))
        if inside.strip():
            shift = indent if shift is None else min(shift, indent)
        out.append(mark.lstrip() + inside[min(shift or 0, indent):])
    return out


def _as_text(piece):
    """*piece* begins a paragraph: "2024. That was" is no list there."""
    match = _BLOCK_START_RE.match(piece)
    if not match:
        return piece
    at = match.start(2) if match.group(1) else match.start()
    return piece[:at] + "\\" + piece[at:]


def _with_definitions(text, before, after):
    """The addresses of links written as [words][name] stand in lines of
    their own, which show nothing: each half gets those it uses."""
    for match in _DEFINITION_RE.finditer(text):
        line, name = match.group(0), re.escape(match.group(1))
        used = re.compile(rf"\[{name}\](?!:)", re.I)
        if line not in before and used.search(before):
            before += f"\n\n{line}"
        if line not in after and used.search(after):
            after += f"\n\n{line}"
    return before, after


# ── Words ────────────────────────────────────────────────────────────────

def _is_wide(char):
    """Written without spaces between the words (Chinese, Japanese)."""
    return unicodedata.east_asian_width(char) in "WF" and char.isalnum()


def _is_between_words(text, at, start, end):
    if at <= start or at >= end:
        return True
    return (text[at - 1].isspace() or text[at].isspace()
            or (_is_wide(text[at]) and text[at - 1] not in "([{“‘「『（"))


def _place_between_words(text, at, start, end):
    """The nearest place to *at* that is not inside a word; of two equally
    near ones the later, as the word was begun."""
    at = max(start, min(at, end))
    return next(_places(text, at, start, end), at)


def _places(text, at, start, end):
    """The places between words, the nearest to *at* first."""
    at = max(start, min(at, end))
    found = 0
    for away in range(end - start + 1):
        for place in (at + away, at - away) if away else (at,):
            if (start <= place <= end and found < _MOST_PLACES
                    and _is_between_words(text, place, start, end)):
                found += 1
                yield place


# ── Marks within a paragraph ─────────────────────────────────────────────

class _Span:
    """Emphasis, or a link: its text stands from *start* to *end*, between
    the opening mark (from *outer*) and the closing one (to *after*)."""

    def __init__(self, outer, start, end, after):
        self.outer, self.start, self.end, self.after = (
            outer, start, end, after)

    def open(self, text):
        return text[self.outer:self.start]

    def close(self, text):
        return text[self.end:self.after]


def _outside_of_marks(text, at, start, end, known):
    """(place, the spans open there, outermost first, the places of marks
    that are only characters): *at* moved out of whatever cannot be cut, and
    out of a span of which only the mark would stand on one side."""
    whole, spans, loose = known
    for _ in range(len(whole) + 2 * len(spans) + 2):
        moved = at
        for a, b in whole:
            if a < moved < b:
                moved = a if moved - a < b - moved else b
        open_there = []
        for span in spans:
            if not span.outer < moved < span.after:
                continue
            if moved <= span.start or not text[
                    span.start:moved].strip(" \t\n*_~["):
                moved = span.outer
            elif moved >= span.end or not text[
                    moved:span.end].strip(" \t\n*_~]"):
                moved = span.after
            else:
                open_there.append(span)
        if moved == at:
            return at, sorted(open_there, key=lambda s: s.outer), loose
        at = moved
    return start, [], loose


def _brackets(text, start, end):
    """{where a [ or ( stands: where it is closed}."""
    pairs, i = {}, start
    open_at = {"[": [], "(": []}
    while i < end:
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if char == "`":
            i = _code_end(text, i, end) or _end_of_run(text, i, end)
            continue
        if char in "[(":
            open_at[char].append(i)
        elif char in "])" and open_at["[" if char == "]" else "("]:
            pairs[open_at["[" if char == "]" else "("].pop()] = i
        i += 1
    return pairs


def _end_of_run(text, at, end):
    stop = at
    while stop < end and text[stop] == text[at]:
        stop += 1
    return stop


def _code_end(text, at, end):
    """The end of the code span that begins at *at*, or None."""
    length = _end_of_run(text, at, end) - at
    match = re.compile(rf"(?<!`)`{{{length}}}(?!`)").search(
        text, at + length, end)
    return match.end() if match else None


def _marks(text, start, end):
    """([(from, to)] of what is never cut, [_Span], {places of emphasis
    marks without a partner})."""
    whole, spans, runs, i = [], [], [], start
    link_ends, brackets = {}, _brackets(text, start, end)
    names = {match.group(1).lower() for match in _DEFINITION_RE.finditer(text)}
    while i < end:
        char = text[i]
        if char == "\\" and i + 1 < end and text[i + 1] in _ESCAPABLE:
            whole.append((i, i + 2))
            i += 2
        elif char == "`":
            stop = _code_end(text, i, end)
            if stop:
                whole.append((i, stop))
                i = stop
            else:
                i = _end_of_run(text, i, end)
        elif char == "<" and re.compile(r"<[^<>\n]+>").match(text, i, end):
            stop = text.index(">", i) + 1
            whole.append((i, stop))
            i = stop
        elif char == "h" and (i == start or not text[i - 1].isalnum()) \
                and _URL_RE.match(text, i, end):
            stop = i + len(_URL_RE.match(text, i, end).group(0)
                           .rstrip("?!.,:*_~'\""))
            whole.append((i, stop))
            i = stop
        elif char == "[" or (char == "!" and text[i + 1:i + 2] == "["):
            at = i + (char == "!")
            close = brackets.get(at)
            stop = _link_end(text, close, brackets) if close else None
            if stop and char == "!":
                whole.append((i, stop))
                i = stop
            elif stop:
                spans.append(_Span(i, i + 1, close, stop))
                link_ends[close] = stop
                i += 1
            elif close and text[at + 1:close].lower() in names:
                whole.append((i, close + 1))
                i = close + 1
            else:
                i += 1 + (char == "!")
        elif i in link_ends:
            whole.append((i, link_ends[i]))
            i = link_ends[i]
        elif char in "*_~":
            stop = _end_of_run(text, i, end)
            runs.append(_run(text, i, stop, start, end))
            i = stop
        else:
            i += 1
    # Emphasis and a line through words don't cross: the kind that comes
    # first in the paragraph decides, as in the parser of the web page.
    first = [run["char"] == "~" for run in runs[:1]]
    for is_line in (first + [not kind for kind in first]):
        spans += _emphasis(
            [run for run in runs if (run["char"] == "~") == is_line], spans)
    marks = {i for span in spans
             for i in (*range(span.outer, span.start),
                       *range(span.end, span.after))}
    loose = {i for run in runs if run["opens"] or run["closes"]
             for i in range(run["from"], run["to"]) if i not in marks}
    return whole, spans, loose


def _link_end(text, close, brackets):
    """The end of the link whose words are closed at *close*: after its
    (address) or [name]. None: no link."""
    stop = brackets.get(close + 1)
    if stop is None or (text[close + 1] == "[" and stop == close + 2):
        return None
    return stop + 1


def _is_mark(char):
    return unicodedata.category(char)[0] in "PS"


def _run(text, at, stop, start, end):
    """A run of ``*``, ``_`` or ``~``, and whether it can open or close
    (CommonMark 6.2, left- and right-flanking; beside another such run it
    can do both, as in the web page's parser)."""
    char = text[at]
    before = text[at - 1] if at > start else " "
    after = text[stop] if stop < end else " "
    left = not after.isspace() and (
        not _is_mark(after) or before.isspace() or _is_mark(before)
        or after in "*_~")
    right = not before.isspace() and (
        not _is_mark(before) or after.isspace() or _is_mark(after)
        or before in "*_~")
    opens, closes = left, right
    if char == "_":
        opens = left and (not right or before.isspace() or _is_mark(before))
        closes = right and (not left or after.isspace() or _is_mark(after))
    return {"char": char, "at": at, "stop": stop, "length": stop - at,
            "from": at, "to": stop, "opens": opens, "closes": closes}


def _emphasis(runs, around):
    """The spans that the *runs* make, as CommonMark pairs them: both marks
    of one stand in the same of the spans *around* them."""
    for run in runs:
        inside = [s for s in around if s.start <= run["at"] < s.end]
        run["in"] = max(inside, key=lambda s: s.start) if inside else None
    spans, open_runs = [], []
    for run in runs:
        while run["closes"] and run["at"] < run["stop"]:
            index = next((i for i in range(len(open_runs) - 1, -1, -1)
                          if _are_pair(open_runs[i], run)), None)
            if index is None:
                break
            opener = open_runs[index]
            # What was opened in between stays as written.
            del open_runs[index + 1:]
            left = opener["stop"] - opener["at"]
            size = (left if run["char"] == "~" else
                    2 if left >= 2 and run["stop"] - run["at"] >= 2 else 1)
            spans.append(_Span(opener["stop"] - size, opener["stop"],
                               run["at"], run["at"] + size))
            opener["stop"] -= size
            run["at"] += size
            if opener["stop"] == opener["at"]:
                open_runs.pop()
        if run["opens"] and run["at"] < run["stop"]:
            open_runs.append(run)
    return spans


def _are_pair(opener, closer):
    if (opener["char"] != closer["char"]
            or opener["in"] is not closer["in"]):
        return False
    if closer["char"] == "~":
        return opener["length"] == closer["length"] <= 2
    size, other = (run["stop"] - run["at"] for run in (closer, opener))
    return not ((opener["closes"] or closer["opens"])
                and size % 3 and (size + other) % 3 == 0)
