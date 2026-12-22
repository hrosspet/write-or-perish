"""A person's own material cut into passages (A.230,
docs/ALCHEMICAL-MODE.md): at its headings, then at paragraphs, to roughly
250 to 900 words each. Text in, passages out; nothing is stored here."""
import math
import re

# ── Heuristics (docs/ALCHEMICAL-MODE.md, "Heuristics introduced") ───────
# A section of up to MOST_WORDS stays whole; a longer one is cut into parts
# of about AIM_WORDS, none of them under LEAST_WORDS where it can be joined.
MOST_WORDS = 900
AIM_WORDS = 600
LEAST_WORDS = 250
# A section shorter than this (a "Part One", an epigraph) goes with the one
# after it. A short section above it stays a passage of its own: a book of
# short pieces is one piece a passage.
SECTION_WORDS = 60
# More passages than this make a map too long for a meeting: then sections
# under LEAST_WORDS are joined too.
MOST_PASSAGES = 1500
TITLE_CHARS = 200
# A line in capitals that comes back this often is a page's running head.
RUNNING_HEAD = 4

# The expressions that read a whole line take time in proportion to its
# length, whatever is in it: a file is anybody's, and a slow one would stop
# the web worker for everybody it serves.
_ATX = re.compile(r"^ {0,3}#{1,6}\s+(\S.*)$")
_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-{3,})\s*$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")
_NAMED = re.compile(
    r"^(?:(?:chapter|part|book|section|lesson|letter|appendix)\s+"
    r"[\w-]+\b.{0,60}|prologue|epilogue|introduction|preface|foreword|"
    r"afterword|conclusion|[IVXLC]{1,7}\.?)$", re.IGNORECASE)
_WIDE = re.compile(r"[\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff]")
_SENTENCE = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？])")
_LINK = re.compile(r"!?\[([^\[\]]*)\]\([^()]*\)")


def words_of(text):
    """How many words *text* has. Scripts without spaces count two
    characters a word, and so does nothing else: an unbroken run of other
    characters counts one word for every twelve."""
    return max(len(text.split()), len(_WIDE.findall(text)) // 2,
               len(text) // 12)


def clean(text):
    """Line ends as "\\n", a page break as an empty line, no character a
    database cannot hold."""
    return re.sub(r"\r\n?", "\n", text.replace("\x00", "")).replace(
        "\f", "\n\n")


def _title(line):
    title = re.sub(r"[*_`]+", "", _LINK.sub(r"\1", line))
    return " ".join(title.split())[:TITLE_CHARS] or None


def _marked_headings(lines):
    """{line number: (title, lines the heading takes)} of the Markdown
    headings, those inside code left out."""
    found, fence = {}, None
    for i, line in enumerate(lines):
        mark = _FENCE.match(line)
        if mark:
            fence = None if fence == mark.group(1) else fence or mark.group(1)
        if fence or mark:
            continue
        atx = _ATX.match(line)
        if atx:
            # "# Title ##": the marks at the end are not of the title.
            title = _title(atx.group(1).rstrip().rstrip("#").rstrip())
            if title:
                found[i] = (title, 1)
        elif (line.strip() and len(line) <= TITLE_CHARS
                and i + 1 < len(lines) and _UNDERLINE.match(lines[i + 1])
                and (i == 0 or not lines[i - 1].strip())):
            found[i] = (_title(line), 2)
    return found


def _plain_headings(lines):
    """The same for a text without Markdown headings: lines that stand
    alone and are called "Chapter 3" and the like, or are in capitals."""
    found, capitals = {}, {}
    for i, line in enumerate(lines):
        text = line.strip()
        alone = (text and len(text) <= 80
                 and (i == 0 or not lines[i - 1].strip())
                 and (i + 1 == len(lines) or not lines[i + 1].strip()))
        if not alone:
            continue
        if _NAMED.match(text):
            found[i] = (_title(text), 1)
        elif text.isupper() and sum(c.isalpha() for c in text) >= 4:
            capitals.setdefault(text, []).append(i)
    for text, places in capitals.items():
        if len(places) < RUNNING_HEAD:
            found.update({i: (_title(text), 1) for i in places})
    return found


def _sections(text):
    """[(title or None, text)] in order."""
    lines = clean(text).split("\n")
    headings = _marked_headings(lines) or _plain_headings(lines)
    out, title, start = [], None, 0
    for i in sorted(headings):
        out.append((title, "\n".join(lines[start:i]).strip()))
        title, start = headings[i][0], i + headings[i][1]
    out.append((title, "\n".join(lines[start:]).strip()))
    return [(t, body) for t, body in out if t or body]


def _joined(sections, least):
    """Sections under *least* words go with the one after them (the last
    with the one before). The longest of those joined gives its title; the
    other titles stay in the text."""
    # The words waiting are counted as they come: a file can be headings only.
    out, waiting, words = [], [], 0

    def close():
        main = max(range(len(waiting)),
                   key=lambda i: (words_of(waiting[i][1]), -i))
        parts = [part for i, (title, body) in enumerate(waiting)
                 for part in ((None if i == main else title), body) if part]
        out.append((waiting[main][0], "\n\n".join(parts)))

    for section in sections:
        waiting.append(section)
        words += words_of(section[1])
        if words >= least:
            close()
            waiting, words = [], 0
    if waiting:
        if out:
            waiting.insert(0, out.pop())
        close()
    return [(title, body) for title, body in out if body]


def _slices(text):
    """*text* without paragraphs or sentences to cut at, in pieces of about
    AIM_WORDS, at a space where there is one."""
    step = max(1, int(len(text) * AIM_WORDS / words_of(text)))
    text = text.strip()
    out, start = [], 0
    while len(text) - start > step:
        at = text.rfind(" ", start + (step - 100 if step > 200 else 1),
                        start + step)
        at = at if at > start else start + step
        out.append(text[start:at].strip())
        start = at
        while start < len(text) and text[start].isspace():
            start += 1
    return [p for p in (*out, text[start:]) if p]


def _pieces(body):
    """The paragraphs of a section, one longer than MOST_WORDS cut at its
    sentences: [(text, what stands in front of it when joined)]."""
    out = []
    for paragraph in re.split(r"\n[ \t]*\n+", body):
        if not paragraph.strip():
            continue
        if words_of(paragraph) <= MOST_WORDS:
            out.append((paragraph.strip("\n"), "\n\n"))
            continue
        first = True
        for sentence in _SENTENCE.split(paragraph):
            parts = [sentence.strip()] if words_of(sentence) <= AIM_WORDS \
                else _slices(sentence)
            for part in parts:
                if part:
                    out.append((part, "\n\n" if first else " "))
                    first = False
    return out


def _cut(body):
    """A section in passages."""
    total = words_of(body)
    if total <= MOST_WORDS:
        return [body]
    aim = total / math.ceil(total / AIM_WORDS)
    out, held = [], 0
    for piece, joint in _pieces(body):
        words = words_of(piece)
        if out and held + words <= MOST_WORDS and held + words / 2 <= aim:
            out[-1] += joint + piece
            held += words
        else:
            out.append(piece)
            held = words
    if len(out) > 1 and words_of(out[-1]) < LEAST_WORDS \
            and words_of(out[-2]) + words_of(out[-1]) <= MOST_WORDS:
        out[-2:] = ["\n\n".join(out[-2:])]
    return out


def split(text):
    """[(section number from 1, part of it from 1, title or None, text)]
    of a whole text, in order."""
    sections = _sections(text)
    for least in (SECTION_WORDS, LEAST_WORDS):
        out = [(number, part, title, passage)
               for number, (title, body) in enumerate(
                   _joined(sections, least), 1)
               for part, passage in enumerate(_cut(body), 1)]
        if len(out) <= MOST_PASSAGES:
            break
    return out
